"""Non-destructive grouping of normalized contacts for display only."""
import re
import unicodedata

# Only explicitly recognizable line labels are stripped. Never guess from
# arbitrary words in a name or collapse similar spellings.
LABELS = r'(?:home|business|work|office|mobile|cell|personal|fax|other|main|landline|direct|desk)(?:[\s-]+(?:phone(?:[\s-]+line)?|line|number|tel))?'
SUFFIX = re.compile(r'\s*(?:\(('+LABELS+r')\)|\[('+LABELS+r')\]|\s*[-–—,:/]\s*('+LABELS+r')|\s+('+LABELS+r'))\s*$', re.I)
EXT = re.compile(r'(?:\s*(?:ext\.?|extension|x|#)\s*|;ext=)([0-9]+)\s*$', re.I)


def name_parts(value):
    value = ' '.join(str(value or '').split())
    m = SUFFIX.search(value)
    if m and len(value[:m.start()].split()) >= 2:
        label = next(g for g in m.groups() if g)
        label = re.sub(r'[\s-]+(?:phone(?:[\s-]+line)?|line|number|tel)$', '', label, flags=re.I).casefold()
        return value[:m.start()].strip(), {'cell':'Mobile','work':'Business','office':'Office'}.get(label, label.title())
    return value, ''


def name_key(value):
    return unicodedata.normalize('NFKC', ' '.join(value.split())).casefold()


def phone_key(value):
    value = str(value).strip()
    m = EXT.search(value)
    base = value[:m.start()].strip() if m else value
    ext = m.group(1) if m else ''
    if not re.fullmatch(r'\+?[0-9\s().-]+', base):
        return ('literal', value.casefold())
    digits = re.sub(r'\D', '', base)
    if len(digits) == 11 and digits.startswith('1'):
        return ('nanp', digits[1:], ext)
    if len(digits) == 10 and not base.startswith('+'):
        return ('nanp', digits, ext)
    # Do not treat a local 7-digit number as a 10-digit number, or strip
    # foreign country codes or extensions.
    return ('phone', '+' if base.startswith('+') else '', digits, ext)


def merge_contacts(contacts, separate_ids=()):
    separate_ids = set(separate_ids)
    buckets = {}
    single_keys = {}
    for c in contacts:
        display, label = name_parts(c['name'])
        # Use the actual display name when it has an explicit line label.
        # Graph's givenName/surname can contain that same label (or stale data).
        # Never drop arbitrary descriptive suffixes just because quick_name
        # omits them: repair/service notes can identify different people.
        name = display
        key = ('name', name_key(name)) if c['id'] not in separate_ids and len(name.split()) >= 2 and not name.startswith('(') and not any(ch.isdigit() for ch in name) else ('id', c['id'])
        if key[0]=='id' and c['id'] not in separate_ids and len(name.split())==1 and not name.startswith('('):
            # A single given name is insufficient for grouping different lines.
            # An exact name AND an identical number is enough for deduplication.
            tokens=[(name_key(name), phone_key(n)) for n in c['phones'] if str(n).strip()]
            existing=list(dict.fromkeys(single_keys[t] for t in tokens if t in single_keys))
            if existing:
                key=existing[0]
                for other in existing[1:]:
                    buckets[key].extend(buckets.pop(other))
                    for t,k in list(single_keys.items()):
                        if k==other: single_keys[t]=key
            for t in tokens: single_keys[t]=key
        buckets.setdefault(key, []).append((c, name, label))
    result = []
    for records in buckets.values():
        records.sort(key=lambda item: (bool(item[2]), item[0].get('source') != 'microsoft', item[0]['id']))
        first, name, _ = records[0]
        # Leave ordinary single records untouched except for number deduplication.
        merged = dict(first)
        members = [c for c, _, _ in records]
        merged['member_ids'] = tuple(c['id'] for c in members)
        merged['members'] = members
        if len(records) > 1:
            merged['name'] = merged['quick_name'] = name
        companies = list(dict.fromkeys(c['company'] for c in members if c['company']))
        merged['company'] = ' / '.join(companies)
        merged['email'] = ', '.join(dict.fromkeys(e.strip() for c in members for e in c['email'].split(',') if e.strip()))
        lines = {}
        for c, _, suffix in records:
            for number in c['phones']:
                key = phone_key(number)
                line = lines.setdefault(key, {'number': number, 'labels': []})
                if str(number).startswith('+1') and not str(line['number']).startswith('+1'):
                    line['number'] = number
                labels = c.get('phone_labels', {}).get(number, [])
                if isinstance(labels,str): labels=[labels]
                for label in ([suffix] if suffix else []) + labels:
                    if label and label not in line['labels']: line['labels'].append(label)
        merged['lines'] = list(lines.values())
        merged['phones'] = [line['number'] for line in merged['lines']]
        result.append(merged)
    return sorted(result, key=lambda c: (c['name'].casefold(),c['id']))
