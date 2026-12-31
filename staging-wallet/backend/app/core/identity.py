"""Input formatting only. A valid format is not verified identity."""
import re

RESERVED = {'admin', 'administrator', 'root', 'support', 'system', 'staff', 'security', 'billing', 'api', 'official', 'null', 'undefined'}
CONSENT_VERSION = 'identity-submission-v1'

def validate_username(raw: str) -> str:
    value = raw.strip().lower()
    if not re.fullmatch(r'[a-z][a-z0-9_]{2,19}', value):
        raise ValueError('Username must be 3–20 characters, start with a letter, and use letters, digits or underscores')
    if value in RESERVED or value.startswith('zionhilt'):
        raise ValueError('That username is reserved')
    return value

def normalize_phone(raw: str) -> str:
    value = re.sub(r'[\s().-]', '', raw)
    if re.fullmatch(r'0[0-9]{10}', value): value = '+234' + value[1:]
    elif re.fullmatch(r'234[0-9]{10}', value): value = '+' + value
    if not re.fullmatch(r'\+[1-9][0-9]{9,14}', value):
        raise ValueError('Enter a valid phone number, such as 08012345678 or +2348012345678')
    return value

def normalize_id_number(kind: str, raw: str) -> str:
    value = re.sub(r'[\s/-]', '', raw).upper()
    if kind == 'national_id':
        if not re.fullmatch(r'[0-9]{11}', value): raise ValueError('A National ID (NIN) is exactly 11 digits')
    elif kind == 'drivers_license':
        if not re.fullmatch(r'[A-Z0-9]{8,20}', value) or not re.search(r'[0-9]', value):
            raise ValueError("A driver's license number is 8–20 letters/digits and includes a digit")
    else: raise ValueError('Choose a supported ID type')
    if len(set(value)) == 1: raise ValueError('Enter a valid ID number')
    return value
