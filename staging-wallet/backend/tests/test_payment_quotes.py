import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from jose import jwt
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.config import PlatformConfig
from app.models.transaction import Transaction
from app.models.payment import Beneficiary
from app.models.user import User
from test_wallet_safety import wallet, balance, reconcile


def quote(wallet, operation='transfer', user=0, **changes):
    body = {'operation':operation,'amount':100}
    if operation == 'transfer': body['recipient_identifier']='user1@example.com'
    if operation == 'withdraw': body.update(bank_account_number='0123456789',bank_code='058')
    body.update(changes)
    return wallet['api'][0].post('/api/wallet/quote',json=body,headers=wallet['headers'][user])


def test_quote_matches_actual_fee_and_moves_no_money(wallet):
    wallet['fund'](1000)
    with Session(wallet['api'][1]) as db:
        count = len(db.execute(select(Transaction)).scalars().all())
        cfg=db.get(PlatformConfig,1); cfg.transaction_fee_rate=Decimal('.025'); db.commit()
    response=quote(wallet)
    assert response.status_code==200
    data=response.json()
    assert (data['amount'],data['fee_amount'],data['total'])==('100.00','2.50','102.50')
    assert data['destination']['name']=='Customer 1' and data['currency']=='NGN'
    assert 'user1@example.com' not in data['quote_token']
    with Session(wallet['api'][1]) as db: assert len(db.execute(select(Transaction)).scalars().all())==count
    result=wallet['send']('transfer',{'recipient_identifier':'user1@example.com','amount':100,'pin':'5294','quote_token':data['quote_token']})
    assert result.status_code==201 and result.json()['fee_amount']==2.5
    assert balance(wallet)==Decimal('897.50')
    reconcile(wallet)


def test_expired_quote_and_changed_fee_require_review_but_completed_replay_still_works(wallet):
    wallet['fund'](1000)
    data=quote(wallet).json()
    claims=jwt.decode(data['quote_token'],settings.JWT_SECRET_KEY,algorithms=[settings.JWT_ALGORITHM])
    claims['exp']=datetime.now(timezone.utc)-timedelta(seconds=1)
    expired=jwt.encode(claims,settings.JWT_SECRET_KEY,algorithm=settings.JWT_ALGORITHM)
    payload={'recipient_identifier':'user1@example.com','amount':100,'pin':'5294','quote_token':expired}
    assert wallet['send']('transfer',payload).status_code==409
    payload['quote_token']=data['quote_token']
    with Session(wallet['api'][1]) as db:
        db.get(PlatformConfig,1).transaction_fee_rate=Decimal('.03');db.commit()
    assert wallet['send']('transfer',payload).status_code==409
    data=quote(wallet).json();payload['quote_token']=data['quote_token'];key=str(uuid.uuid4())
    first=wallet['send']('transfer',payload,key=key)
    assert first.status_code==201
    payload['quote_token']=expired
    replay=wallet['send']('transfer',payload,key=key)
    assert replay.status_code==201 and replay.headers['Idempotency-Replayed']=='true'
    assert replay.json()==first.json()
    reconcile(wallet)


def test_quote_binds_user_destination_amount_and_type(wallet):
    wallet['fund'](1000)
    token=quote(wallet).json()['quote_token']
    original={'recipient_identifier':'user1@example.com','amount':100,'pin':'5294','quote_token':token}
    for change in ({'amount':101},{'recipient_identifier':'user2@example.com'}):
        assert wallet['send']('transfer',{**original,**change}).status_code==409
    assert wallet['send']('transfer',original,user=2).status_code==409
    assert wallet['send']('deposit',{'amount':100,'quote_token':token}).status_code==409
    assert balance(wallet)==1000


def test_quote_rechecks_resolved_recipient(wallet):
    wallet['fund'](1000)
    token=quote(wallet).json()['quote_token']
    with Session(wallet['api'][1]) as db:
        db.get(User,wallet['users'][1]).email='changed@example.com';db.flush()
        db.get(User,wallet['users'][2]).email='user1@example.com';db.commit()
    assert wallet['send']('transfer',{'recipient_identifier':'user1@example.com','amount':100,'pin':'5294','quote_token':token}).status_code==409


def test_deposit_and_mock_withdrawal_quotes(wallet):
    assert quote(wallet,'deposit',amount=50).json()['total']=='50.00'
    assert quote(wallet,'deposit',amount=5_000_001).status_code==422
    response=quote(wallet,'withdraw')
    assert response.status_code==200 and response.json()['destination']['account_last4']=='6789'
    assert Decimal(response.json()['total'])==100+Decimal(response.json()['fee_amount'])
    assert '0123456789' not in response.text


def test_paystack_quote_requires_owned_same_mode_beneficiary(wallet,monkeypatch):
    monkeypatch.setattr(settings,'PAYMENT_PROVIDER','paystack')
    monkeypatch.setattr(settings,'PAYSTACK_MODE','test')
    with Session(wallet['api'][1]) as db:
        b=Beneficiary(user_id=wallet['users'][0],mode='test',fingerprint='synthetic',recipient_code='RCP_test',account_name='Synthetic Holder',account_last4='6789',bank_code='058')
        db.add(b);db.commit();bid=str(b.id)
    body={'operation':'withdraw','amount':100,'beneficiary_id':bid}
    client=wallet['api'][0]
    good=client.post('/api/wallet/quote',json=body,headers=wallet['headers'][0])
    assert good.status_code==200 and good.json()['destination']['name']=='Synthetic Holder'
    assert client.post('/api/wallet/quote',json=body,headers=wallet['headers'][1]).status_code==400
    assert client.post('/api/wallet/quote',json={**body,'bank_account_number':'0123456789'},headers=wallet['headers'][0]).status_code==422
    with Session(wallet['api'][1]) as db: db.get(Beneficiary,uuid.UUID(bid)).mode='live';db.commit()
    assert client.post('/api/wallet/quote',json=body,headers=wallet['headers'][0]).status_code==400


def test_quote_is_not_a_login_token_and_does_not_replace_pin(wallet):
    wallet['fund'](1000)
    token=quote(wallet).json()['quote_token']
    client=wallet['api'][0]
    assert client.get('/api/auth/me',headers={'Authorization':'Bearer '+token}).status_code==401
    assert client.post('/api/wallet/quote',json={'operation':'deposit','amount':10}).status_code==401
    assert wallet['send']('transfer',{'recipient_identifier':'user1@example.com','amount':100,'pin':'9999','quote_token':token}).status_code==400
    assert balance(wallet)==1000


def test_valid_deposit_quote_posts_the_reviewed_credit(wallet):
    data=quote(wallet,'deposit',amount=50).json()
    response=wallet['send']('deposit',{'amount':50,'quote_token':data['quote_token']})
    assert response.status_code==201 and response.json()['fee_amount']==0
    assert balance(wallet)==Decimal(data['total'])==50
    reconcile(wallet)
