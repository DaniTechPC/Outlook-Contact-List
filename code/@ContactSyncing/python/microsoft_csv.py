"""Read local Outlook CSV exports and simple manual contact lists (no writes)."""
import csv
import hashlib
import io
import json
import re


def header_key(value):
    return re.sub(r'[^a-z0-9]', '', value.casefold())


NAMES = ('name', 'fullname', 'displayname', 'contactname')
FIRST = ('firstname', 'givenname', 'first')
LAST = ('lastname', 'surname', 'familyname', 'last')
MIDDLE = ('middlename', 'middle')
COMPANY = ('company', 'companyname', 'organization', 'organisation', 'businessname')
PHONE_TYPES = {
    'business': 'Business', 'work': 'Business', 'office': 'Office',
    'home': 'Home', 'mobile': 'Mobile', 'cell': 'Mobile', 'cellular': 'Mobile',
    'other': 'Other', 'primary': 'Main', 'main': 'Main', 'personal': 'Personal',
    'car': 'Car', 'assistant': 'Assistant', 'callback': 'Callback',
    'companymain': 'Business', 'businessfax': 'Fax', 'homefax': 'Fax',
    'otherfax': 'Fax', 'fax': 'Fax', 'pager': 'Pager', 'isdn': 'ISDN',
    'radio': 'Radio', 'telex': 'Telex', 'ttytdd': 'TTY/TDD',
}


def phone_label(key):
    key = re.sub(r'\d+$', '', key)
    if key in ('phone', 'phones', 'phonenumber', 'telephone', 'number', 'tel'):
        return 'Other'
    for suffix in ('phonenumber', 'telephone', 'phone', 'number', 'tel'):
        if key.endswith(suffix):
            key = key[:-len(suffix)]
            break
    return PHONE_TYPES.get(key)


def email_header(key):
    return bool(re.fullmatch(r'(?:email(?:[123])?(?:address)?|emailaddress[123]|emailaddresses)', key))


def known(key):
    return key in NAMES + FIRST + LAST + MIDDLE + COMPANY or phone_label(key) is not None or email_header(key)


def unquote_export(value):
    # The application's CSV exporter protects spreadsheet formula prefixes
    # with a leading apostrophe. Recover that literal value on re-import.
    return value[1:] if value.startswith(("'=", "'+", "'-", "'@")) else value


def parse_csv(path):
    raw = path.read_bytes()
    if raw.startswith((b'\xff\xfe', b'\xfe\xff')):
        text = raw.decode('utf-16')
    else:
        try:
            text = raw.decode('utf-8-sig')
        except UnicodeDecodeError:
            text = raw.decode('cp1252')
    if not text.strip():
        raise ValueError('Empty CSV file.')
    # Choose the separator by recognized column names, not data rows, which
    # may contain quoted commas, semicolon-separated phones or notes.
    candidates = []
    for delimiter in (',', ';', '\t'):
        reader = csv.reader(io.StringIO(text, newline=''), delimiter=delimiter, strict=True)
        try:
            headers = next((r for r in reader if any(v.strip() for v in r)), [])
        except csv.Error:
            continue
        keys = [header_key(v) for v in headers]
        candidates.append((sum(known(k) for k in keys), delimiter, keys, reader))
    if not candidates:
        raise ValueError('Invalid CSV header.')
    _, _, keys, reader = max(candidates, key=lambda c: c[0])
    if not any(k in NAMES + FIRST + LAST + COMPANY or phone_label(k) or email_header(k) for k in keys):
        raise ValueError('Unrecognized CSV headers. Use Name, Company, Phone, Email or Outlook export headers.')
    records = {}
    try:
        for row in reader:
            if not any(v.strip() for v in row):
                continue
            if len(row) != len(keys):
                raise ValueError(f'CSV row ending at line {reader.line_num} has the wrong number of columns.')
            fields = [(key, unquote_export(value.strip())) for key, value in zip(keys, row)]
            def get(aliases):
                return next((v for alias in aliases for k, v in fields if k == alias and v), '')
            person = ' '.join(filter(None, (get(FIRST), get(MIDDLE), get(LAST))))
            company = get(COMPANY)
            emails = list(dict.fromkeys(v for k, v in fields if email_header(k) and v))
            labels = {}
            for key, value in fields:
                label = phone_label(key)
                if not label or not value:
                    continue
                # Preserve RFC3966 extensions while supporting the program's
                # own semicolon-separated Phones export.
                for number in re.split(r';(?!\s*ext=)|\r?\n', value, flags=re.I):
                    number = unquote_export(number.strip())
                    if number:
                        bucket = labels.setdefault(number, [])
                        if label not in bucket:
                            bucket.append(label)
            name = get(NAMES) or person or company or (emails[0] if emails else '')
            if not name and not labels:
                continue  # blank or irrelevant fields, not a usable contact
            name = name or '(Unnamed contact)'
            record = {'name': name, 'quick_name': person, 'company': company,
                      'phones': list(labels), 'phone_labels': labels, 'email': ', '.join(emails),
                      'source': 'microsoft_csv'}
            # Content-derived IDs remain stable across row reordering. Keep
            # these distinct from Graph IDs and from other import files.
            payload = json.dumps(record, ensure_ascii=False, sort_keys=True)
            key = hashlib.sha256((path.name.casefold() + '\0' + payload).encode('utf-8')).hexdigest()[:32]
            record['id'] = 'microsoft_csv:' + key
            # Add sort metadata after hashing: existing CSV IDs and favorites stay stable.
            record.update(first_name=get(FIRST), last_name=get(LAST))
            records[record['id']] = record
    except csv.Error as exc:
        raise ValueError(f'Invalid CSV near line {reader.line_num}: {exc}') from exc
    return list(records.values())
