"""Programs offered by the unversioned curriculum, sharing its saved module credit.

AI Literacy is one module; Workflow Architect is the other ten. A learner who
completed them before the programs were drawn this way holds the certificate."""
import datetime
from dataclasses import dataclass

from app.models.certification import RETIRED_PROGRAM_IDS, CertificationProgramId, CertificationProgress, ProgramCredential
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
        # A certificate already issued stands, whatever the program's modules
        # are now: Architect had eight when some were earned.
        issued = (getattr(record, 'program_credentials', None) or {}).get(self.id)
        if issued is not None and not certified:
            certified = True
            earned_at = _completion_date({'completed_at': issued.certified_at})
        max_star_bonus = LEGACY_STAR_BONUS_XP * LEGACY_MAXIMUM_STARS
        return {
            'program_id': self.id, 'course_title': self.title, 'description': self.description,
            'module_ids': list(self.module_ids), 'modules_total': len(rows), 'modules_completed': completed,
            'certified': certified, 'certified_at': earned_at.isoformat() if earned_at else None,
            'total_xp': xp, 'level': next(name for name, minimum in reversed(rubric.LEVELS) if xp >= minimum),
            'maximum_xp': sum(rubric.MODULE_XP[mid] + max_star_bonus for mid in self.module_ids),
        }


PROGRAMS: dict[CertificationProgramId, CertificationProgram] = {
    'ai_literacy': CertificationProgram(
        'ai_literacy', 'AI Literacy',
        'Learn what AI is good and bad at, and how to check its answers against sources before you rely on them.',
        ('ai_literacy',),
    ),
    'architect': CertificationProgram(
        'architect', 'Workflow Architect',
        'Run your first extraction and map a process, then design multi-step workflows, validate their outputs, and manage batch runs and sharing across teams.',
        ('foundations', 'process_mapping', 'workflow_design', 'extraction_engine', 'multi_step', 'advanced_nodes',
         'output_delivery', 'validation_qa', 'batch_processing', 'governance'),
    ),
}


def program_for_module(module_id: str) -> CertificationProgram:
    return next(program for program in PROGRAMS.values() if module_id in program.module_ids)

def program_credential_id(progress_id: str, program_id: CertificationProgramId) -> str:
    return f'{progress_id.upper()}-{program_id.upper()}'


def current_credential_id(credential_id: str) -> str:
    """A credential id issued under a retired program id, as it is known now."""
    for retired, current in RETIRED_PROGRAM_IDS.items():
        if credential_id.endswith(f'-{retired.upper()}'):
            return credential_id[: -len(retired)] + current.upper()
    return credential_id


def earned_programs(progress: CertificationProgress, *, award: bool = False) -> dict[CertificationProgramId, ProgramCredential]:
    """A saved statement is kept as it was earned: an Architect certificate
    from when that program had eight modules stays an Architect certificate.

    An enrolled record's statements are read as saved, unless ``award`` says
    the record is enrolled in the original course's frozen continuation (the
    same eleven modules), where a completion still earns a program."""
    saved = dict(progress.program_credentials)
    if (progress.enrollment_id or progress.course_version) and not award:
        return saved
    for program_id, program in PROGRAMS.items():
        if program_id in saved:
            continue
        summary = program.progress(progress)
        if summary['certified']:
            saved[program_id] = ProgramCredential(
                course_title=program.title, module_count=len(program.module_ids), level=summary['level'],
                certified_at=summary['certified_at'],
            )
    return saved


async def program_credentials_for_user(user_id: str) -> dict[str, tuple[CertificationProgramId, ProgramCredential]]:
    rows = await CertificationProgress.find(CertificationProgress.user_id == user_id).to_list()
    result = {}
    for row in rows:
        for program_id, credential in earned_programs(row).items():
            result[program_credential_id(str(row.id), program_id)] = (program_id, credential)
    return result
