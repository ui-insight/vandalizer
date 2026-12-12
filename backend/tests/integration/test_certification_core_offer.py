"""Offer the staged Core course to learners on the legacy course, end to end.

Uses the operator commands only: the QA staging script, the release offer
command and the legacy certificate preservation. A partial learner, a learner
with the ten later modules, and a full graduate each see the offer and can
switch; the graduate only once the original certificate is preserved, and
keeps it.
"""
import datetime
import importlib.util
from pathlib import Path

import pytest

from app.models.certification import CertificationProgress
from app.models.user import User
from app.services.certification_versions import legacy_credentials
from app.services.certification_versions.authoring import offer, withdraw_offer
from app.services.certification_versions.catalog import CourseCatalog, CourseCatalogError
from app.services.certification_versions.course_updates import optional_update_available
from app.services.certification_versions.credentials import CredentialRepository
from app.services.certification_versions.rubrics import legacy_20261002 as legacy
from app.services.certification_versions.upgrade_comparison import UpgradeComparison
from app.services.certification_versions.upgrade_delivery import UpgradeDelivery
from tests.integration import test_certification_release_rehearsal as rehearsal

repo = rehearsal.repo
pytestmark = rehearsal.pytestmark
spec = importlib.util.spec_from_file_location('manage_release', Path(__file__).resolve().parents[3] / 'scripts/manage_certification_release.py')
manage = importlib.util.module_from_spec(spec)
spec.loader.exec_module(manage)
UTC = datetime.timezone.utc


async def learner(user_id, modules, *, name=None):
    when = datetime.datetime(2026, 3, 31, tzinfo=UTC)
    rows = {mid: {'completed': True, 'stars': 1, 'xp_earned': legacy.MODULE_XP[mid], 'completed_at': when.isoformat()} for mid in modules}
    full = len(modules) == len(legacy.MODULE_ORDER)
    await User(user_id=user_id, name=name or '', email=user_id + '@example.test').insert()
    await CertificationProgress(user_id=user_id, modules=rows, total_xp=sum(legacy.MODULE_XP[mid] for mid in modules),
                                certified=full, certified_at=when if full else None).insert()


async def switch(repo, user_id, core):
    enrollment = await repo.current(user_id)
    service = UpgradeDelivery(repo)
    preview = await service.preview(user_id, enrollment.uuid, core)
    if not preview['choice']['available']:
        return preview['choice']['reason']
    decision = await service.accept(user_id, preview['choice']['request'])
    await service.activate(user_id, decision['activation_request'])
    return (await repo.current(user_id)).course_version


async def test_core_is_offered_to_legacy_learners_and_graduates_switch_after_preservation(repo, tmp_path, monkeypatch):
    staging = tmp_path / 'core-qa'
    manifests = rehearsal.stage.prepare(staging)
    core = next(version for version in manifests if version != rehearsal.LEGACY)
    rehearsal.deploy(monkeypatch, staging)
    await learner('partial', legacy.MODULE_ORDER[:1])
    await learner('ten', legacy.MODULE_ORDER[1:])
    await learner('graduate', legacy.MODULE_ORDER, name='Grace Graduate')
    rehearsal.stage.publish_qa(staging, inventory=await rehearsal.observed_inventory(), reason='Core QA', actor='test')
    catalog = repo.catalog = CourseCatalog(staging)

    # Nothing is offered until the operator says so.
    for user_id in ('partial', 'ten', 'graduate'):
        await repo.ensure_initial(user_id)
    graduate = await repo.current('graduate')
    assert graduate.course_version == rehearsal.LEGACY and graduate.provenance == 'legacy_version_unknown'
    legacy_package = catalog.load(rehearsal.LEGACY)
    assert optional_update_available(legacy_package) is False
    assert (await UpgradeComparison(repo).options('graduate', graduate.uuid))['courses'] == []

    # The offer command: only a published course, never to its own learners.
    with pytest.raises(CourseCatalogError, match='own learners'):
        offer(catalog, core, core)
    with pytest.raises(CourseCatalogError, match='outcome contract'):
        offer(catalog, core, rehearsal.LEGACY)
    monkeypatch.setattr('sys.argv', ['manage', '--catalog-root', str(staging), 'offer', core, '--to', rehearsal.LEGACY])
    manage.main()
    assert catalog.registry()['optional_upgrade_offers'] == {rehearsal.LEGACY: [core]}
    assert offer(catalog, rehearsal.LEGACY, core) == [core]  # Repeating it changes nothing.
    assert optional_update_available(legacy_package) is True
    assert [course['course_version'] for course in (await UpgradeComparison(repo).options('graduate', graduate.uuid))['courses']] == [core]

    # Learners without a certificate can switch now; the graduate cannot yet.
    assert await switch(repo, 'partial', core) == core
    assert await switch(repo, 'ten', core) == core
    assert await switch(repo, 'graduate', core) == 'unfinished_course_work'

    # Preservation: a reviewed dry run, then exactly that plan.
    database = CertificationProgress.get_motor_collection().database
    plan = await legacy_credentials.dry_run(database)
    assert plan['to_preserve'] == 1 and plan['skipped'] == {'not_certified': 2} and plan['without_completion_date'] == 0
    assert 'graduate' not in str(plan)  # Reports carry pseudonymous keys only.
    with pytest.raises(legacy_credentials.PreservationChanged):
        await legacy_credentials.apply(repo, database, expected_plan_sha256='stale')
    result = await legacy_credentials.apply(repo, database, expected_plan_sha256=plan['plan_sha256'])
    assert result['complete'] is True and result['preserved'] == 1
    again = await legacy_credentials.dry_run(database)
    assert again['to_preserve'] == 0 and again['skipped']['already_preserved'] == 1
    [record] = await CredentialRepository().list('graduate')
    assert record.learner_name == 'Grace Graduate' and record.certified_at.startswith('2026-03-31')
    assert record.provenance == 'legacy_completion_unverified' and record.course_version is None

    # Now the graduate can switch, and keeps the original certificate.
    assert await switch(repo, 'graduate', core) == core
    assert [item.credential_id for item in await CredentialRepository().list('graduate')] == [record.credential_id]
    original = await repo.progress.find_one({'user_id': 'graduate', 'enrollment_id': None})
    assert original['certified'] is True and len(original['modules']) == len(legacy.MODULE_ORDER)

    # Withdrawing the offer hides it; nobody who switched is moved back.
    assert withdraw_offer(catalog, rehearsal.LEGACY, core) == []
    assert 'optional_upgrade_offers' not in catalog.registry()
    assert optional_update_available(legacy_package) is False
    assert (await repo.current('partial')).course_version == core


async def test_a_learner_whose_course_cannot_load_is_reported_and_the_run_continues(repo, monkeypatch):
    from app.services.certification_versions.catalog import CourseCatalogError as CatalogError
    from app.services.certification_versions.credentials import CredentialRepository as Credentials
    for user_id in ('first', 'second'):
        await learner(user_id, legacy.MODULE_ORDER)
        await repo.ensure_initial(user_id)
    original = Credentials.preserve_legacy

    async def broken_for_first(self, repository, user_id, enrollment_id, name):
        if user_id == 'first':
            raise CatalogError('Unknown course version')
        return await original(self, repository, user_id, enrollment_id, name)
    monkeypatch.setattr(Credentials, 'preserve_legacy', broken_for_first)
    database = CertificationProgress.get_motor_collection().database
    plan = await legacy_credentials.dry_run(database)
    result = await legacy_credentials.apply(repo, database, expected_plan_sha256=plan['plan_sha256'])
    assert result['preserved'] == 1 and result['failed'] == 1 and result['complete'] is False and result['remaining'] == 1
    assert {row['user_key']: row.get('error') for row in result['users']} == {
        legacy_credentials.user_key('first'): 'CourseCatalogError', legacy_credentials.user_key('second'): None}


def test_learner_name_falls_back_to_email_then_account_id():
    assert legacy_credentials.learner_name({'name': ' Ada ', 'email': 'a@x'}, 'u') == 'Ada'
    assert legacy_credentials.learner_name({'name': '', 'email': 'a@x'}, 'u') == 'a@x'
    assert legacy_credentials.learner_name(None, 'u') == 'u'
