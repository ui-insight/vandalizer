"""Schema-1 identity for newly issued unversioned program credentials."""
import hashlib
import json
from types import SimpleNamespace

import pytest
from bson import ObjectId

from app.services.certification_programs import PROGRAMS, program_storage_key
from app.services.certification_versions.catalog import CourseCatalogError
from app.services.certification_versions.credentials import (
    PROGRAM_CREDENTIAL_PROVENANCE, CredentialRepository, CredentialSnapshot, program_id_for_record,
)


def completed_progress(user_id: str, program_id: str) -> SimpleNamespace:
    program = PROGRAMS[program_id]
    return SimpleNamespace(
        id=ObjectId(), user_id=user_id, legacy_course_eligible=False,
        enrollment_id=None, course_version=None,
        modules={module_id: {
            'completed': True, 'stars': 2, 'xp_earned': 150,
            'completed_at': f'2026-01-{index + 1:02d}T12:00:00+00:00', 'attempts': 1,
        } for index, module_id in enumerate(program.module_ids)},
        total_xp=150 * len(program.module_ids), level='builder',
    )


def raw_record(record: CredentialSnapshot) -> dict:
    serialized = json.dumps(record.model_dump(mode='json'), sort_keys=True, separators=(',', ':'))
    return {
        'uuid': record.credential_id, 'user_id': record.user_id, 'enrollment_id': record.enrollment_id,
        'record_json': serialized, 'record_sha256': hashlib.sha256(serialized.encode()).hexdigest(),
    }


def test_program_preparation_is_schema_one_with_stable_per_learner_program_identity():
    progress = completed_progress('learner', 'essentials')
    first = CredentialRepository.prepare_program(progress, PROGRAMS['essentials'], 'Original learner')
    repeated = CredentialRepository.prepare_program(progress, PROGRAMS['essentials'], 'Changed learner')
    other_program = CredentialRepository.prepare_program(
        completed_progress('learner', 'architect'), PROGRAMS['architect'], 'Original learner')
    other_learner = CredentialRepository.prepare_program(
        completed_progress('another-learner', 'essentials'), PROGRAMS['essentials'], 'Original learner')

    assert first.schema_version == 1 and not hasattr(first, 'credential_scope')
    assert first.provenance == PROGRAM_CREDENTIAL_PROVENANCE
    assert first.credential_title == first.course_title == 'Vandalizer Essentials'
    assert first.enrollment_id == program_storage_key('learner', 'essentials')
    assert first.enrollment_id == repeated.enrollment_id
    assert first.credential_id == repeated.credential_id
    assert len({first.credential_id, other_program.credential_id, other_learner.credential_id}) == 3
    assert program_id_for_record(first) == 'essentials'
    assert program_id_for_record(other_program) == 'architect'
    assert first.learner_name == 'Original learner' and repeated.learner_name == 'Changed learner'
    assert first.certified_at == '2026-01-03T12:00:00+00:00'
    assert [item['module_id'] for item in first.evidence] == list(PROGRAMS['essentials'].module_ids)


def test_program_decode_rejects_a_key_that_does_not_belong_to_the_learner_and_program():
    record = CredentialRepository.prepare_program(
        completed_progress('learner', 'essentials'), PROGRAMS['essentials'], 'Original learner')
    restored = CredentialRepository.decode(raw_record(record))
    assert restored.model_dump() == record.model_dump()

    raw = raw_record(record)
    raw['enrollment_id'] = program_storage_key('another-learner', 'essentials')
    with pytest.raises(CourseCatalogError, match='identity'):
        CredentialRepository.decode(raw)
