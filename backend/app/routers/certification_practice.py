"""Optional practice challenges: list them, and check one against the learner's
own workspace. Read-only; no certification progress is read or written."""
from fastapi import APIRouter, Depends, HTTPException

from app.dependencies import get_current_user
from app.models.user import User
from app.services import certification_practice

router = APIRouter()


@router.get('/practice', response_model=None)
async def list_practice_challenges(user: User = Depends(get_current_user)) -> dict:
    return await certification_practice.list_challenges()


@router.get('/practice/{challenge_id}/check', response_model=None)
async def check_practice_challenge(challenge_id: str, user: User = Depends(get_current_user)) -> dict:
    result = await certification_practice.check_challenge(user, challenge_id)
    if result is None:
        raise HTTPException(status_code=404, detail='Unknown practice challenge')
    return result
