"""Read common UTF-8 vCard 3.0/4.0 exports; original files remain untouched."""
import hashlib
import re
from app_paths import CONTACTS_DIR


def unescape(value):
    return re.sub(r'\\([nN,;\\])', lambda m: '\n' if m[1].lower() == 'n' else m[1], value)


def parse_vcf(path, source="phone"):
    data = path.read_text(encoding='utf-8-sig')
    lines = re.sub(r'\r?\n[ \t]', '', data).splitlines()
    result, card = [], None
    for line in lines:
        if line.upper() == 'BEGIN:VCARD':
            if card is not None: raise ValueError('Nested vCard.')
            card = {}
        elif line.upper() == 'END:VCARD':
            if card is None: raise ValueError('Unexpected END:VCARD.')
            if card.get('VERSION', [''])[0] not in ('3.0','4.0'):
                raise ValueError('Only vCard 3.0/4.0 is supported in this pilot.')
            name = unescape(card.get('FN',[''])[0])
            if not name:
                name = ' '.join(unescape(x) for x in card.get('N',[''])[0].split(';') if x).strip()
            phones = [unescape(re.sub(r'^tel:', '', v, flags=re.I)) for v in card.get('TEL',[])]
            uid = card.get('UID',[''])[0] or repr((name, phones, card.get('EMAIL',[]), card.get('ORG',[])))
            key = hashlib.sha256((path.name+'\0'+uid).encode()).hexdigest()[:24]
            labels = {}
            for raw, types in card.get('_TEL_TYPES', []):
                phone = unescape(re.sub(r'^tel:', '', raw, flags=re.I))
                labels.setdefault(phone, []).extend(types)
            # N stores family and given names separately from the formatted
            # display name (FN). Keep display and existing IDs unchanged.
            structured = re.split(r'(?<!\\);', card.get('N',[''])[0])
            search_name = ' '.join(unescape(structured[i]).strip() for i in (1,0)
                                   if i < len(structured) and structured[i].strip())
            result.append({'phone_labels': labels, 'id':source+':'+key,'name':name or '(Unnamed contact)',
                           'search_name':search_name,
                           'first_name':unescape(structured[1]).strip() if len(structured)>1 else '',
                           'last_name':unescape(structured[0]).strip() if structured else '',
                           'company':unescape(card.get('ORG',[''])[0]),
                           'phones':list(dict.fromkeys(v for v in phones if v)),
                           'email':', '.join(unescape(v) for v in card.get('EMAIL',[]))})
            card = None
        elif card is not None:
            if ':' not in line: raise ValueError('Invalid vCard field.')
            field, value = line.split(':',1)
            name = field.split(';',1)[0].split('.')[-1].upper()
            if name in ('FN','N','ORG','TEL','EMAIL','UID','VERSION'):
                if 'ENCODING=QUOTED-PRINTABLE' in field.upper() or 'ENCODING=BASE64' in field.upper():
                    raise ValueError('Legacy encoded contact fields are not supported.')
                card.setdefault(name,[]).append(value)
                if name == 'TEL':
                    types = []
                    for parameter in field.split(';')[1:]:
                        if parameter.upper().startswith('TYPE='):
                            types.extend({'CELL':'Mobile','WORK':'Business','HOME':'Home','FAX':'Fax','VOICE':'Voice','OTHER':'Other','MAIN':'Main'}.get(t.upper()) for t in parameter[5:].strip('"').split(','))
                    card.setdefault('_TEL_TYPES', []).append((value, [t for t in types if t and t != 'Voice']))
        elif line.strip(): raise ValueError('Unexpected data outside vCard.')
    if card is not None or not result: raise ValueError('Incomplete or empty vCard file.')
    return result


def scan_folder(folder_name, source):
    folder = CONTACTS_DIR / folder_name
    return [(path, parse_vcf(path, source)) for path in sorted(folder.glob('*'))
            if path.is_file() and path.suffix.lower() == '.vcf']


def scan_phone():
    return scan_folder('Phone', 'phone')


def scan_google():
    return scan_folder('GoogleContacts', 'google')
