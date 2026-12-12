"""Restartable preservation of certificates earned in the unversioned course.

A learner who graduated before enrollments existed has no issuance record;
the original course marked them certified and nothing more. Until that
certificate is preserved, a switch to another course is refused
(``credential_preservation``), so a graduate cannot take up an offered course.

Run after the enrollment backfill. The dry run only reads. Apply runs only the
exact plan an operator reviewed, through ``CredentialRepository.preserve_legacy``
(insert-only, keyed by enrollment, so a repeat or an interrupted run returns
the same record). No progress, credit, date or enrollment is changed.

The name on a preserved certificate is the profile name today, falling back
to the account email or ID, because the old system did not keep the name it
printed (docs/certification-v5-transition-policy.md). The date is the
original completion date, or none when the old record has none.
"""
from collections import Counter
import hashlib

from bson import ObjectId
from motor.motor_asyncio import AsyncIOMotorDatabase

from .catalog import CourseCatalogError
from .credentials import CredentialRepository
from .enrollments import EnrollmentConflict, EnrollmentRepository
from .legacy_backfill import digest, user_key

COLLECTIONS = {'enrollments': 'certification_enrollments', 'progress': 'certification_progress',
               'credentials': 'certification_credentials', 'users': 'user'}


class PreservationChanged(ValueError):
    pass


def learner_name(user: dict | None, user_id: str) -> str:
    user = user or {}
    for field in ('name', 'email'):
        value = user.get(field)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return user_id


async def _candidates(database: AsyncIOMotorDatabase, *, max_records: int) -> tuple[list[dict], Counter]:
    """Backfilled legacy enrollments whose progress is certified and that have
    no issuance record yet, with the reason any other one is left alone."""
    enrollments = await database[COLLECTIONS['enrollments']].find(
        {'provenance': 'legacy_version_unknown'}).sort('_id', 1).limit(max_records + 1).to_list(None)
    if len(enrollments) > max_records:
        raise ValueError('Preservation record limit exceeded; no partial plan is available')
    preserved = {row['enrollment_id'] for row in await database[COLLECTIONS['credentials']].find(
        {'enrollment_id': {'$in': [row['uuid'] for row in enrollments]}}, {'enrollment_id': 1}).to_list(None)}
    rows: list[dict] = []
    skipped: Counter[str] = Counter()
    for enrollment in enrollments:
        if enrollment['uuid'] in preserved:
            skipped['already_preserved'] += 1
            continue
        try:
            progress = await database[COLLECTIONS['progress']].find_one(
                {'_id': ObjectId(enrollment['progress_id']), 'user_id': enrollment['user_id']})
        except Exception:
            progress = None
        if progress is None:
            skipped['progress_missing'] += 1
            continue
        if progress.get('pending_credential'):
            skipped['pending_issuance'] += 1  # A versioned issuance in flight; recovery owns it.
            continue
        if progress.get('certified') is not True:
            skipped['not_certified'] += 1
            continue
        certified_at = progress.get('certified_at')
        rows.append({'user_id': enrollment['user_id'], 'enrollment_id': enrollment['uuid'],
                     'certified_at': certified_at.isoformat() if hasattr(certified_at, 'isoformat') else certified_at,
                     'progress_sha256': digest(progress)})
    return rows, skipped


def _plan(rows: list[dict], skipped: Counter) -> dict:
    users = [{'user_key': user_key(row['user_id']),
              'enrollment_key': hashlib.sha256(row['enrollment_id'].encode()).hexdigest()[:16],
              'has_completion_date': row['certified_at'] is not None,
              'progress_sha256': row['progress_sha256']} for row in rows]
    plan = {'schema_version': 1, 'kind': 'legacy_credential_preservation_plan',
            'to_preserve': len(users), 'without_completion_date': sum(not row['has_completion_date'] for row in users),
            'skipped': dict(sorted(skipped.items())), 'users': users,
            'limits': ['Only enrollments made by the legacy backfill are considered; run the backfill first.',
                       'The name printed is the current profile name, email or account ID; the old system kept no issued name.',
                       'A record whose original completion date is missing is preserved without a date, never with today\'s.']}
    plan['plan_sha256'] = digest(plan)
    return plan


async def dry_run(database: AsyncIOMotorDatabase, *, max_records: int = 100000) -> dict:
    rows, skipped = await _candidates(database, max_records=max_records)
    return {'dry_run': True, **_plan(rows, skipped)}


async def apply(repository: EnrollmentRepository, database: AsyncIOMotorDatabase, *, expected_plan_sha256: str,
                max_records: int = 100000) -> dict:
    rows, skipped = await _candidates(database, max_records=max_records)
    plan = _plan(rows, skipped)
    if plan['plan_sha256'] != expected_plan_sha256:
        raise PreservationChanged('Records changed since the reviewed dry run; review a fresh dry run before applying')
    credentials = CredentialRepository()
    users = {row['user_id']: row for row in await database[COLLECTIONS['users']].find(
        {'user_id': {'$in': [row['user_id'] for row in rows]}}, {'user_id': 1, 'name': 1, 'email': 1}).to_list(None)}
    results = []
    for row in rows:
        entry: dict[str, object] = {'user_key': user_key(row['user_id'])}
        try:
            record = await credentials.preserve_legacy(repository, row['user_id'], row['enrollment_id'],
                                                       learner_name(users.get(row['user_id']), row['user_id']))
            entry.update(preserved=True, has_completion_date=record.certified_at is not None)
        except (EnrollmentConflict, CourseCatalogError, ValueError) as exc:
            # One learner's failure is reported, and the run goes on to the
            # next, so the report always says which certificates were saved.
            entry.update(preserved=False, error=type(exc).__name__)
        results.append(entry)
    after, after_skipped = await _candidates(database, max_records=max_records)
    preserved = sum(1 for row in results if row['preserved'] is True)
    return {'dry_run': False, 'plan_sha256': plan['plan_sha256'], 'preserved': preserved,
            'failed': len(results) - preserved, 'users': results,
            'remaining': len(after), 'skipped_after': dict(sorted(after_skipped.items())),
            'complete': not after and preserved == len(rows)}
