"""What the workspace home receives about recent work and documents."""
import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest


def notice(**kw):
    return SimpleNamespace(**dict(uuid='a1', item_kind='search_set', item_id='set1',
        item_name='test', severity='warning', alert_type='regression',
        message='Score fell', previous_score=95, current_score=85,
        created_at=datetime.datetime(2026, 10, 9, tzinfo=datetime.timezone.utc),
        acknowledged=False, review_state='new', save=AsyncMock(), **kw))


@pytest.mark.asyncio
async def test_home_payload_supplies_activity_identity_and_ready_owned_documents():
    from contextlib import ExitStack
    from unittest.mock import MagicMock
    from app.routers import config

    now = datetime.datetime.now(datetime.timezone.utc)
    activity = SimpleNamespace(id='activity1', type='search_set_run', title='Budget review',
        last_updated_at=now, status='completed', search_set_uuid='set1', workflow=None, meta_summary={})
    rows = {
        'SmartDocument': [SimpleNamespace(uuid='doc1', title='Award notice.pdf')],
        'Workflow': [], 'SearchSet': [SimpleNamespace(uuid='set1', title='test')],
        'LibraryItem': [], 'TeamMembership': [], 'Automation': [],
        'KnowledgeBase': [], 'ChatConversation': [], 'ActivityEvent': [activity],
    }
    models = {}
    user = SimpleNamespace(user_id='owner', first_session_completed=True, last_login_at=None, save=AsyncMock())
    with ExitStack() as stack:
        for name, data in rows.items():
            model = stack.enter_context(patch.object(config, name))
            query = MagicMock()
            query.sort.return_value = query
            query.limit.return_value = query
            query.to_list = AsyncMock(return_value=data)
            query.count = AsyncMock(return_value=len(data))
            model.find.return_value = query
            models[name] = model
        stack.enter_context(patch.object(config, 'has_earned_certification', AsyncMock(return_value=False)))
        alerts = stack.enter_context(patch('app.models.quality_alert.QualityAlert.find'))
        alerts.return_value.sort.return_value.limit.return_value.to_list = AsyncMock(return_value=[notice()])
        validations = stack.enter_context(patch('app.models.validation_run.ValidationRun.find'))
        validations.return_value.sort.return_value.to_list = AsyncMock(return_value=[])
        result = await config.get_onboarding_status(user)
        # Quality notices still shape the guidance text but are not sent to the home.
        assert not hasattr(result, 'active_alerts')
        assert result.recent_activity[0].item_kind == 'search_set'
        assert result.recent_activity[0].item_id == 'set1'
        assert result.recent_documents[0].title == 'Award notice.pdf'
        assert alerts.call_args.args[0]['$or'] == [{'item_kind': 'search_set', 'item_id': {'$in': ['set1']}}]
        doc_query = models['SmartDocument'].find.call_args.args[0]
        assert doc_query['user_id'] == 'owner'
        assert doc_query['task_status'] == 'complete'
        assert doc_query['soft_deleted'] == {'$ne': True}
        assert doc_query['raw_text'] == {'$type': 'string', '$ne': ''}
