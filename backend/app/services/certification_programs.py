"""Programs offered by the unversioned curriculum, sharing its saved module credit."""
import datetime
from dataclasses import dataclass
from uuid import NAMESPACE_URL, uuid5

from app.models.certification import CertificationProgramId, CertificationProgress
from app.services.certification_versions.rubrics import legacy_20261002 as rubric


LEGACY_STAR_BONUS_XP = 25
LEGACY_MAXIMUM_STARS = 3


def _completion_date(row: dict) -> datetime.datetime | None:
    value = row.get('completed_at')
    if isinstance(value, str):
        try:
            value = datetime.datetime.fromisoformat(value)
        except ValueError:
            return None
    if not isinstance(value, datetime.datetime):
        return None
    return value if value.tzinfo else value.replace(tzinfo=datetime.timezone.utc)


@dataclass(frozen=True)
class CertificationProgram:
    id: CertificationProgramId
    title: str
    description: str
    module_ids: tuple[str, ...]

    def progress(self, record: CertificationProgress) -> dict:
        rows = [record.modules.get(mid, {}) for mid in self.module_ids]
        completed = sum(row.get('completed') is True for row in rows)
        certified = completed == len(rows)
        xp = sum(row.get('xp_earned', 0) for row in rows)
        # Older module credit may lack dates. The PDF can identify that
        # explicitly instead of substituting today's date.
        dates = [date for row in rows if (date := _completion_date(row)) is not None]
        earned_at = max(dates) if certified and len(dates) == len(rows) else None
        max_star_bonus = LEGACY_STAR_BONUS_XP * LEGACY_MAXIMUM_STARS
        return {
            'program_id': self.id, 'course_title': self.title, 'description': self.description,
            'module_ids': list(self.module_ids), 'modules_total': len(rows), 'modules_completed': completed,
            'certified': certified, 'certified_at': earned_at.isoformat() if earned_at else None,
            'total_xp': xp, 'level': next(name for name, minimum in reversed(rubric.LEVELS) if xp >= minimum),
            'maximum_xp': sum(rubric.MODULE_XP[mid] + max_star_bonus for mid in self.module_ids),
        }


def program_storage_key(user_id: str, program_id: CertificationProgramId) -> str:
    """Stable repository key for a program issuance, not an enrollment UUID.

    The existing credential collection has a unique enrollment_id index. A
    deterministic per-learner/program key lets that index enforce one issuance
    without inventing a CertificationEnrollment for the unversioned course.
    """
    return uuid5(NAMESPACE_URL, f'vandalizer:certification-program:{user_id}:{program_id}').hex


PROGRAMS: dict[CertificationProgramId, CertificationProgram] = {
    'essentials': CertificationProgram(
        'essentials', 'Vandalizer Essentials',
        'Check AI answers against sources, run your first extraction, and identify a repeatable task in your office.',
        ('ai_literacy', 'foundations', 'process_mapping'),
    ),
    'architect': CertificationProgram(
        'architect', 'Vandalizer Architect',
        'Design multi-step workflows, validate their outputs, and manage batch runs and sharing across teams.',
        ('workflow_design', 'extraction_engine', 'multi_step', 'advanced_nodes', 'output_delivery',
         'validation_qa', 'batch_processing', 'governance'),
    ),
}


def program_for_module(module_id: str) -> CertificationProgram:
    return next(program for program in PROGRAMS.values() if module_id in program.module_ids)
