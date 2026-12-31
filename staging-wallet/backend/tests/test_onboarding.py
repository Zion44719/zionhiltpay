"""Synthetic identity submissions only; no government verification is simulated."""
import json
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from cryptography.fernet import Fernet
from pydantic import SecretStr
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.user import User
from app.models.otp import OTPCode
from app.models.audit import AuditLog

def payload(**changes):
    return dict(full_name='Synthetic Customer', username='synthetic_one', email='onboarding@example.com',
        phone_number='08012345678', password='StrongPass123', preferred_otp_channel='email',
        id_type='national_id', id_number='12345678901', consent_id_processing=True, **changes)

def data(**changes):
    result=payload()
    result.update(changes)
    return result

def test_signup_encrypts_id_records_consent_and_preserves_challenge_contract(api):
    client, engine, deliveries=api
    p=payload()
    response=client.post('/api/auth/register',json=p)
    assert response.status_code==201
    result=response.json()
    assert result['challenge_id'] and result['code_length']==6
    assert result['username']=='synthetic_one' and len(result['account_number'])==10
    assert result['kyc_status']=='submitted'
    assert p['id_number'] not in response.text and p['password'] not in response.text
    with Session(engine) as session:
        user=session.get(User,uuid.UUID(result['user_id']))
        assert user.id_number_enc != p['id_number'] and p['id_number'] not in user.id_number_enc
        assert Fernet(settings.DATA_ENCRYPTION_KEY.get_secret_value().encode()).decrypt(user.id_number_enc.encode()).decode()==p['id_number']
        assert user.id_number_last4=='8901' and len(user.id_number_hash)==64
        assert user.identity_consent_at and user.identity_consent_version=='identity-submission-v1'
        assert user.id_submitted_at and user.kyc_level==0 and user.kyc_status=='submitted'
        audit=json.dumps([entry.details for entry in session.execute(select(AuditLog)).scalars()])
        assert p['id_number'] not in audit and user.id_number_enc not in audit
    assert client.post('/api/auth/login',json={'email':p['email'],'password':p['password']}).status_code==403
    assert client.post('/api/auth/otp/verify',json={'challenge_id':result['challenge_id'],'code':deliveries[-1][1]}).status_code==200
    login=client.post('/api/auth/login',json={'email':'SYNTHETIC_ONE','password':p['password']})
    assert login.status_code==200
    profile=client.get('/api/auth/me',headers={'Authorization':'Bearer '+login.json()['access_token']})
    assert profile.status_code==200 and profile.json()['kyc_status']=='submitted'
    assert profile.json()['account_number']==result['account_number']
    assert p['id_number'] not in profile.text and 'id_number_enc' not in profile.text and 'id_number_hash' not in profile.text

@pytest.mark.parametrize('field,value', [('username','admin'),('username','ab'),('username','1hello'),
    ('id_type','passport'),('id_number','12345'),('id_number','１１１２２３３４５６７'),
    ('id_number','11111111111'),('consent_id_processing',False),('consent_id_processing','true')])
def test_invalid_identity_or_consent_is_rejected_without_echo(api,field,value):
    p=data(**{field:value})
    response=api[0].post('/api/auth/register',json=p)
    assert response.status_code==422
    assert p['password'] not in response.text and str(p['id_number']) not in response.text
    with Session(api[1]) as session:
        assert session.execute(select(User)).scalars().all()==[]

@pytest.mark.parametrize('field',['username','id_type','id_number','consent_id_processing'])
def test_new_signup_requires_all_onboarding_fields(api,field):
    p=payload(); del p[field]
    assert api[0].post('/api/auth/register',json=p).status_code==422

def test_driver_license_normalization_and_duplicate_id_guard(api):
    p=data(id_type='drivers_license',id_number='test-lic/1234')
    assert api[0].post('/api/auth/register',json=p).status_code==201
    duplicate=data(username='another_user',email='other@example.com',phone_number='+2348012345679',
                   id_type='drivers_license',id_number='TESTLIC1234')
    response=api[0].post('/api/auth/register',json=duplicate)
    assert response.status_code==409 and duplicate['id_number'] not in response.text
    with Session(api[1]) as session:
        assert len(session.execute(select(User)).scalars().all())==1

def test_username_availability_and_duplicate_registration_race(api):
    client=api[0]
    assert client.get('/api/auth/username-available',params={'username':'ADMIN'}).json()['available'] is False
    assert client.get('/api/auth/username-available',params={'username':'synthetic_one'}).json()['available'] is True
    first=payload()
    second=data(username='SYNTHETIC_ONE',email='second@example.com',phone_number='+2348012345679',id_number='22345678901')
    with ThreadPoolExecutor(max_workers=2) as pool:
        statuses=list(pool.map(lambda p: client.post('/api/auth/register',json=p).status_code,[first,second]))
    assert sorted(statuses)==[201,409]
    assert client.get('/api/auth/username-available',params={'username':'Synthetic_One'}).json()['available'] is False
    with Session(api[1]) as session: assert len(session.execute(select(User)).scalars().all())==1

def test_missing_or_invalid_storage_keys_fail_closed(api,monkeypatch):
    for key in ('', 'not-a-key'):
        monkeypatch.setattr(settings,'DATA_ENCRYPTION_KEY',SecretStr(key))
        assert api[0].get('/api/auth/registration-options').json()['identity_submission'] is False
        assert api[0].post('/api/auth/register',json=payload()).status_code==503
    with Session(api[1]) as session:
        assert session.execute(select(User)).scalars().all()==[]
        assert session.execute(select(OTPCode)).scalars().all()==[]

def test_disabled_channels_are_not_advertised(api,monkeypatch):
    monkeypatch.setattr(settings,'EMAIL_PROVIDER','disabled')
    monkeypatch.setattr(settings,'SMS_PROVIDER','disabled')
    options=api[0].get('/api/auth/registration-options').json()
    assert options=={'email':False,'sms':False,'identity_submission':True}

def test_legacy_identity_migration_is_repeatable_and_preserves_balances(database):
    schema='test_legacy_identity_'+uuid.uuid4().hex
    sql=(Path(__file__).resolve().parents[2]/'db/migrations/004_identity_onboarding.sql').read_text()
    with database[0].connect().execution_options(isolation_level='AUTOCOMMIT') as connection:
        connection.exec_driver_sql(f'CREATE SCHEMA "{schema}"')
        try:
            connection.exec_driver_sql(f'SET search_path TO "{schema}"')
            connection.exec_driver_sql('CREATE TABLE users (id UUID PRIMARY KEY, email TEXT)')
            connection.exec_driver_sql("INSERT INTO users VALUES ('00000000-0000-0000-0000-000000000001','legacy@example.com')")
            connection.exec_driver_sql('CREATE TABLE legacy_balance (balance NUMERIC)')
            connection.exec_driver_sql('INSERT INTO legacy_balance VALUES (100.00)')
            connection.exec_driver_sql(sql)
            before=connection.exec_driver_sql('SELECT account_number FROM users').scalar_one()
            connection.exec_driver_sql(sql)
            row=connection.exec_driver_sql('SELECT account_number,username,kyc_status,id_number_enc,identity_consent_at FROM users').one()
            assert row==(before,None,'not_submitted',None,None) and len(before)==10
            assert connection.exec_driver_sql('SELECT balance FROM legacy_balance').scalar_one()==100
        finally:
            connection.exec_driver_sql(f'SET search_path TO "{database[2]}"')
            connection.exec_driver_sql(f'DROP SCHEMA "{schema}" CASCADE')
