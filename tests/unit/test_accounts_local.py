import sqlite3
import pytest
from echomeet.accounts.local import LocalAccountStore, AccountService
from echomeet.accounts.store import AccountError, Role

@pytest.fixture
def accounts(tmp_path):
    store=LocalAccountStore(tmp_path/'accounts.sqlite3')
    return AccountService(store)

def test_first_admin_is_unique_and_password_is_salted(accounts):
    admin=accounts.initialize_admin('owner','correct horse 123')
    assert admin.role is Role.ADMIN
    assert accounts.current_user() is None
    with pytest.raises(AccountError):
        accounts.initialize_admin('other','another long password')
    assert not accounts.login('owner','wrong')
    assert accounts.login('owner','correct horse 123')
    accounts.create_member('alice','correct horse 123')
    with sqlite3.connect(accounts.store.path) as db:
        rows=db.execute('select salt,password_hash from accounts').fetchall()
    assert rows[0][0]!=rows[1][0] and rows[0][1]!=rows[1][1]
    assert b'correct horse' not in accounts.store.path.read_bytes()
    accounts.logout(); assert accounts.current_user() is None

def test_member_cannot_create_accounts_and_shared_scope_is_explicit(accounts):
    accounts.initialize_admin('owner','admin password 123')
    accounts.login('owner','admin password 123')
    accounts.create_member('alice','alice password 123')
    accounts.create_member('bob','bob password 123')
    accounts.register_experiment('private')
    accounts.share_experiment('private','alice')
    accounts.logout(); accounts.login('alice','alice password 123')
    assert accounts.can_access('private')
    assert not accounts.can_access('private',raw=True)
    with pytest.raises(AccountError): accounts.create_member('eve','eve password 123')
    with pytest.raises(AccountError): accounts.share_experiment('private','bob')
    accounts.logout(); accounts.login('bob','bob password 123')
    assert not accounts.can_access('private')
    assert not accounts.can_access('unknown')

@pytest.mark.parametrize('password',['','12345','abc'])
def test_short_password_rejected(accounts,password):
    with pytest.raises(AccountError): accounts.initialize_admin('owner',password)

def test_access_checked_in_service_not_only_ui(accounts,tmp_path):
    from echomeet.experiments.service import ExperimentService
    from echomeet.core.session import SessionManager
    from echomeet.sources.bus import EventBus
    from echomeet.core.status import SourceMode
    sessions=SessionManager();sessions.start_session(SourceMode.SIMULATED)
    svc=ExperimentService(tmp_path/'experiments',sessions,EventBus(sessions),accounts=accounts)
    with pytest.raises(AccountError): svc.start_experiment(experiment_id='forbidden')
    accounts.initialize_admin('owner','admin password 123');accounts.login('owner','admin password 123')
    svc.start_experiment(experiment_id='admin-only');svc.stop_experiment()
    accounts.create_member('member','member password 123');accounts.logout();accounts.login('member','member password 123')
    assert not svc.list_experiments()
    with pytest.raises(AccountError): svc.open_replay('admin-only')
    with pytest.raises(AccountError): svc.load_manifest('admin-only')
    with pytest.raises(AccountError): svc.verify('admin-only')

def test_member_cannot_export_shared_raw_without_separate_grant(accounts,tmp_path):
    from echomeet.experiments.service import ExperimentService
    from echomeet.core.session import SessionManager
    from echomeet.sources.bus import EventBus
    from echomeet.core.status import SourceMode
    accounts.initialize_admin('owner','admin password 123');accounts.login('owner','admin password 123')
    accounts.create_member('member','member password 123')
    sessions=SessionManager();sessions.start_session(SourceMode.SIMULATED)
    svc=ExperimentService(tmp_path/'experiments',sessions,EventBus(sessions),accounts=accounts)
    svc.start_experiment(experiment_id='shared');svc.stop_experiment()
    accounts.share_experiment('shared','member')
    accounts.logout();accounts.login('member','member password 123')
    assert len(svc.list_experiments())==1
    with pytest.raises(AccountError): svc.export_experiment('shared',tmp_path/'denied.zip')
    accounts.logout();accounts.login('owner','admin password 123')
    accounts.share_experiment('shared','member',raw=True)
    accounts.logout();accounts.login('member','member password 123')
    assert svc.export_experiment('shared',tmp_path/'allowed.zip').exists()

def test_active_replay_rechecks_access_after_identity_change(accounts,tmp_path):
    from echomeet.experiments.service import ExperimentService
    from echomeet.core.session import SessionManager
    from echomeet.sources.bus import EventBus
    from echomeet.core.status import SourceMode
    from echomeet.core.events import EventEnvelope,EventType,DoaPayload
    from echomeet.core.timebase import now_monotonic_ns,now_utc
    accounts.initialize_admin('owner','admin password 123');accounts.login('owner','admin password 123')
    accounts.create_member('member','member password 123')
    sessions=SessionManager();session=sessions.start_session(SourceMode.SIMULATED);bus=EventBus(sessions)
    svc=ExperimentService(tmp_path/'experiments',sessions,bus,accounts=accounts)
    svc.start_experiment(experiment_id='private')
    bus.publish(EventEnvelope(event_id='e',session_id=session.session_id,sequence=0,
        event_type=EventType.DOA_ESTIMATE,source_mode=SourceMode.SIMULATED,source_id='sim:test',
        monotonic_ns=now_monotonic_ns(),utc=now_utc(),payload=DoaPayload(20.,True,'test',.5)))
    svc.stop_experiment();sessions.end_session();session=sessions.start_session(SourceMode.REPLAY)
    scheduler=svc.open_replay('private');scheduler.bind(session);scheduler.start()
    accounts.login('member','member password 123')
    received=[];bus.subscribe(received.append)
    with pytest.raises(AccountError):scheduler.tick(bus,wall_ns=now_monotonic_ns()+1_000_000)
    assert not received
