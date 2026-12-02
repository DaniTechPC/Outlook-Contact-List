"""Teams click-to-call helpers; no PSTN forwarding changes."""
from urllib.parse import quote
import re

def phone_number(value):
    value = value.strip()
    if not re.fullmatch(r'\+?[\d\s().-]+', value, re.ASCII):
        raise ValueError('Use a phone number without an extension.')
    digits = re.sub(r'\D', '', value)
    if len(digits) == 10 and not value.startswith('+'):
        digits = '1' + digits
    elif not value.startswith('+') and not (len(digits) == 11 and digits.startswith('1')):
        raise ValueError('Use a full international number beginning with +.')
    if not 7 <= len(digits) <= 15:
        raise ValueError('Invalid phone number length.')
    return '+' + digits

def call_url(value):
    return 'https://teams.microsoft.com/l/call/0/0?users=' + quote('4:' + phone_number(value), safe='')

