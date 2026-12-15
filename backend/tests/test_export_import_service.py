"""Tests for pure helpers in app.services.export_import_service.

The async import/export paths are covered by router-level integration tests.
Here we exercise the envelope builder, the envelope validator, and the
task-reference resolver — the functions that don't need a live database.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.services.export_import_service import (
    SCHEMA_VERSION,
    _envelope,
    _reconstruct_task_references,
    _resolve_task_references,
    validate_export_data,
)


class TestEnvelope:
    def test_envelope_has_expected_top_level_shape(self):
        env = _envelope("workflow", "alice@example.edu", [{"a": 1}])
        assert env["vandalizer_export"] is True
        assert env["schema_version"] == SCHEMA_VERSION
        assert env["export_type"] == "workflow"
        assert env["exported_by"] == "alice@example.edu"
        assert env["items"] == [{"a": 1}]
        # exported_at should be an ISO-8601 UTC timestamp string
        assert "T" in env["exported_at"]
        assert env["exported_at"].endswith("+00:00")

    def test_envelope_empty_items_list_still_valid_shape(self):
        env = _envelope("catalog", "sys@example.edu", [])
        assert env["items"] == []
        assert env["export_type"] == "catalog"


class TestValidateExportData:
    def test_non_dict_rejected(self):
        assert validate_export_data([]) == "Invalid JSON: expected an object"
        assert validate_export_data("hello") == "Invalid JSON: expected an object"

    def test_missing_flag_rejected(self):
        err = validate_export_data({"items": [{}]})
        assert err is not None
        assert "vandalizer_export" in err

    def test_unsupported_schema_version_rejected(self):
        err = validate_export_data({
            "vandalizer_export": True,
            "schema_version": 99,
            "export_type": "workflow",
            "items": [{}],
        })
        assert err is not None
        assert "schema version" in err

    def test_supports_v1_and_current_version(self):
        for ver in (1, SCHEMA_VERSION):
            env = {
                "vandalizer_export": True,
                "schema_version": ver,
                "export_type": "workflow",
                "items": [{}],
            }
            assert validate_export_data(env) is None

    def test_unknown_export_type_rejected(self):
        err = validate_export_data({
            "vandalizer_export": True,
            "schema_version": SCHEMA_VERSION,
            "export_type": "nonsense",
            "items": [{}],
        })
        assert err == "Unknown export_type"

    def test_all_recognized_export_types_accepted(self):
        for etype in ("workflow", "search_set", "knowledge_base", "catalog"):
            env = {
                "vandalizer_export": True,
                "schema_version": SCHEMA_VERSION,
                "export_type": etype,
                "items": [{}],
            }
            assert validate_export_data(env) is None, f"{etype} should be valid"

    def test_empty_items_list_rejected(self):
        err = validate_export_data({
            "vandalizer_export": True,
            "schema_version": SCHEMA_VERSION,
            "export_type": "workflow",
            "items": [],
        })
        assert err == "Export file contains no items"

    def test_items_not_a_list_rejected(self):
        err = validate_export_data({
            "vandalizer_export": True,
            "schema_version": SCHEMA_VERSION,
            "export_type": "workflow",
            "items": {"wrong": "shape"},
        })
        assert err == "Export file contains no items"


class TestResolveTaskReferences:
    """The resolver embeds SearchSet / KB / document data into task payloads.

    Beanie calls are patched; we care about the task data transformation only.
    """

    @pytest.mark.asyncio
    async def test_non_extraction_task_passed_through_unchanged(self):
        task_data = {"prompt": "Summarize the document"}
        result = await _resolve_task_references(task_data, "LLMCall")
        assert result == task_data
        # Ensure the helper returned a copy, not the same dict
        assert result is not task_data

    @pytest.mark.asyncio
    async def test_extraction_without_search_set_uuid_is_a_noop(self):
        result = await _resolve_task_references({"other": "data"}, "Extraction")
        assert "_embedded_search_set" not in result

    @pytest.mark.asyncio
    async def test_extraction_task_embeds_search_set_definition(self):
        ss = MagicMock()
        ss.title = "Grant Fields"
        ss.extraction_config = {"mode": "two_pass"}
        ss.domain = "research_admin"
        ss.cross_field_rules = []
        ss.item_order = ["id_a", "id_b"]

        item_a = MagicMock(searchphrase="pi_name", searchtype="extraction",
            title="PI Name", is_optional=False, enum_values=[])
        item_a.id = "id_a"
        item_b = MagicMock(searchphrase="amount", searchtype="extraction",
            title="Amount", is_optional=True, enum_values=[])
        item_b.id = "id_b"

        items_query = MagicMock()
        items_query.to_list = AsyncMock(return_value=[item_b, item_a])  # out of order

        with patch("app.services.export_import_service.SearchSet") as MockSS, \
             patch("app.services.export_import_service.SearchSetItem") as MockSSI:
            MockSS.find_one = AsyncMock(return_value=ss)
            MockSSI.find = MagicMock(return_value=items_query)

            result = await _resolve_task_references(
                {"search_set_uuid": "ss-1"}, "Extraction", internal=True,
            )

        embedded = result["_embedded_search_set"]
        assert embedded["title"] == "Grant Fields"
        assert embedded["extraction_config"] == {"mode": "two_pass"}
        # item_order is respected — id_a comes before id_b regardless of
        # the DB's returned order.
        searchphrases = [it["searchphrase"] for it in embedded["items"]]
        assert searchphrases == ["pi_name", "amount"]

    @pytest.mark.asyncio
    async def test_extraction_with_missing_search_set_skips_embed(self):
        with patch("app.services.export_import_service.SearchSet") as MockSS:
            MockSS.find_one = AsyncMock(return_value=None)
            result = await _resolve_task_references(
                {"search_set_uuid": "ghost"}, "Extraction",
            )
        assert "_embedded_search_set" not in result
        # search_set_uuid is still present for v1 import fallback
        assert result["search_set_uuid"] == "ghost"

    @pytest.mark.asyncio
    async def test_knowledge_base_query_embeds_kb_metadata(self):
        kb = MagicMock()
        kb.title = "NIH Policies"
        kb.description = "Official policy docs"

        # Exported by someone who can open the knowledge base: its name goes
        # into the file. (Without that it is exported as "Unknown".)
        with patch("app.models.knowledge.KnowledgeBase") as MockKB, \
             patch("app.services.access_control.get_authorized_knowledge_base", AsyncMock(return_value=kb)):
            MockKB.find_one = AsyncMock(return_value=kb)
            result = await _resolve_task_references(
                {"kb_uuid": "kb-1"}, "KnowledgeBaseQuery", MagicMock(),
            )

        assert result["_embedded_knowledge_base"] == {
            "title": "NIH Policies",
            "description": "Official policy docs",
        }

    @pytest.mark.asyncio
    async def test_selected_document_marked_non_portable_with_title(self):
        doc = MagicMock()
        doc.title = "Proposal.pdf"
        with patch("app.models.document.SmartDocument") as MockDoc, \
             patch("app.services.access_control.get_authorized_document", AsyncMock(return_value=doc)):
            MockDoc.find_one = AsyncMock(return_value=doc)
            result = await _resolve_task_references(
                {
                    "input_source": "select_document",
                    "selected_document_uuid": "doc-1",
                },
                "Extraction", MagicMock(),
            )

        ref = result["_embedded_document_ref"]
        assert ref["title"] == "Proposal.pdf"
        assert ref["uuid"] == "doc-1"
        assert ref["_portable"] is False
        assert "re-selected" in ref["_note"]


class TestReconstructTaskReferences:
    """On import, task payloads are reconstructed/canonicalized."""

    @pytest.mark.asyncio
    @pytest.mark.parametrize("task_name", ["Formatter", "Format"])
    async def test_formatter_prompt_is_renamed_to_format_template(self, task_name):
        # Older exports store the template under "prompt"; import should
        # canonicalize it to "format_template" so the editor reads it.
        result = await _reconstruct_task_references(
            {"prompt": "**Summary**\n{{content}}"}, task_name, "user-1", "team-1",
        )
        assert result["format_template"] == "**Summary**\n{{content}}"
        assert "prompt" not in result

    @pytest.mark.asyncio
    async def test_formatter_keeps_existing_format_template(self):
        # If both keys are present, the canonical one wins and prompt is left alone.
        result = await _reconstruct_task_references(
            {"format_template": "canonical", "prompt": "legacy"},
            "Formatter", "user-1", "team-1",
        )
        assert result["format_template"] == "canonical"

    @pytest.mark.asyncio
    async def test_prompt_task_prompt_is_left_untouched(self):
        # Non-formatter tasks legitimately use "prompt"; don't rewrite them.
        result = await _reconstruct_task_references(
            {"prompt": "Extract the dates"}, "Prompt", "user-1", "team-1",
        )
        assert result["prompt"] == "Extract the dates"
        assert "format_template" not in result


# ---------------------------------------------------------------------------
# Plain extraction definitions (support ticket: chat-written JSON uploaded to
# "Name the extraction" failed with "missing vandalizer_export flag")
# ---------------------------------------------------------------------------

from app.services import export_import_service as eis  # noqa: E402

CHAT_JSON = {
    "extraction_set_name": "NSF Award Setup",
    "fields": [
        {"field_name": "Award Number", "description": "The NSF award ID", "required": True},
        {"field_name": "Award Type", "allowed_values": ["Standard", "Continuing"], "required": False},
        {"name": "Start Date"},
    ],
}


class TestPlainExtractionExport:
    def test_chat_style_object_with_fields_becomes_a_search_set_export(self):
        env = eis.plain_extraction_export(CHAT_JSON)
        assert validate_export_data(env) is None
        item = env["items"][0]
        assert item["title"] == "NSF Award Setup" and item["set_type"] == "extraction"
        assert item["items"] == [
            {"searchphrase": "Award Number", "description": "The NSF award ID", "is_optional": False},
            {"searchphrase": "Award Type", "enum_values": ["Standard", "Continuing"], "is_optional": True},
            {"searchphrase": "Start Date"},
        ]

    def test_typed_title_wins_over_the_files(self):
        assert eis.plain_extraction_export(CHAT_JSON, "My name")["items"][0]["title"] == "My name"

    @pytest.mark.parametrize("data, names", [
        (["Award Number", "PI Name"], ["Award Number", "PI Name"]),
        ([{"searchphrase": "Sponsor"}, {"label": "Amount", "options": [1, 2]}], ["Sponsor", "Amount"]),
        ({"items": [{"title": "Budget period"}]}, ["Budget period"]),
        ({"Award Number": "The sponsor's ID", "PI": "Lead investigator"}, ["Award Number", "PI"]),
    ])
    def test_accepted_shapes(self, data, names):
        env = eis.plain_extraction_export(data)
        assert [f["searchphrase"] for f in env["items"][0]["items"]] == names

    @pytest.mark.parametrize("data", [
        {}, [], "text", 42,
        {"fields": []},
        {"fields": [{"name": "ok"}, {"description": "no name"}]},  # partly recognised: refused
        {"workflow": {"steps": [1, 2]}},
        {"a": 1},
        ["x"] * (eis.MAX_PLAIN_FIELDS + 1),
    ])
    def test_unrecognised_shapes_are_refused(self, data):
        assert eis.plain_extraction_export(data) is None


def _import_patches():
    ss_cls = MagicMock()
    ss_cls.return_value.insert = AsyncMock()
    item_cls = MagicMock()
    item_cls.return_value.insert = AsyncMock()
    return ss_cls, item_cls, [
        patch.object(eis, "SearchSet", ss_cls),
        patch.object(eis, "SearchSetItem", item_cls),
        patch.object(eis, "_bookmark", AsyncMock()),
        patch.object(eis.name_conflicts, "next_available_name", AsyncMock(side_effect=lambda name, taken: name)),
    ]


class TestImportPlainDefinitions:
    @pytest.mark.asyncio
    async def test_an_extraction_upload_imports_a_plain_field_list_under_the_typed_name(self):
        from contextlib import ExitStack
        ss_cls, item_cls, cms = _import_patches()
        with ExitStack() as stack:
            for cm in cms:
                stack.enter_context(cm)
            await eis.import_search_set(CHAT_JSON, "u1", title="NSF GRANTED Extraction V2", accept_plain=True)
        assert ss_cls.call_args.kwargs["title"] == "NSF GRANTED Extraction V2"
        assert ss_cls.call_args.kwargs["set_type"] == "extraction"
        assert [c.kwargs["searchphrase"] for c in item_cls.call_args_list] == ["Award Number", "Award Type", "Start Date"]
        assert item_cls.call_args_list[1].kwargs["enum_values"] == ["Standard", "Continuing"]
        assert item_cls.call_args_list[1].kwargs["is_optional"] is True

    @pytest.mark.asyncio
    async def test_unrecognised_json_says_what_an_extraction_file_looks_like(self):
        with pytest.raises(ValueError) as e:
            await eis.import_search_set({"hello": 1}, "u1", accept_plain=True)
        assert str(e.value) == eis.NOT_AN_EXTRACTION_FILE
        assert "vandalizer_export" not in str(e.value)

    @pytest.mark.asyncio
    async def test_without_accept_plain_a_field_list_is_still_refused(self):
        # Skill and Formatter uploads must never become extractions.
        with pytest.raises(ValueError, match="missing vandalizer_export"):
            await eis.import_search_set(CHAT_JSON, "u1")

    @pytest.mark.asyncio
    async def test_a_field_list_added_to_an_existing_extraction_keeps_its_settings(self):
        from contextlib import ExitStack
        _ss_cls, item_cls, cms = _import_patches()
        target = MagicMock(uuid="ss-1", extraction_config={"mode": "two_pass"})
        target.save = AsyncMock()
        with ExitStack() as stack:
            for cm in cms:
                stack.enter_context(cm)
            result = await eis.import_search_set(["PI Name"], "u1", target=target, accept_plain=True)
        assert result is target
        assert target.extraction_config == {"mode": "two_pass"}
        target.save.assert_not_awaited()
        assert item_cls.call_args.kwargs["searchset"] == "ss-1"


class TestImportBookmarksPersonally:
    """Support ticket: a new Skill sits in Mine until shared, but an import
    filed its object in the importer's current team library, so it showed in
    every teammate's Library → Team without being shared. The object keeps
    its team stamp; the bookmark is personal."""

    @pytest.mark.asyncio
    async def test_an_imported_set_is_bookmarked_personally(self):
        from contextlib import ExitStack
        ss_cls, _item_cls, cms = _import_patches()
        ensure = AsyncMock()
        with ExitStack() as stack:
            for cm in cms:
                if getattr(cm, "attribute", None) == "_bookmark":
                    continue
                stack.enter_context(cm)
            stack.enter_context(patch("app.services.library_service.ensure_bookmark", ensure))
            await eis.import_search_set(
                CHAT_JSON, "u1", team_id="team1", title="Imported", accept_plain=True,
            )
        assert ss_cls.call_args.kwargs["team_id"] == "team1"
        ensure.assert_awaited_once()
        assert ensure.await_args.args[2] == "u1"
        assert ensure.await_args.kwargs.get("team_id") is None

    @pytest.mark.asyncio
    async def test_an_imported_workflow_is_bookmarked_personally(self):
        wf_cls = MagicMock()
        wf_cls.return_value.insert = AsyncMock()
        ensure = AsyncMock()
        data = eis._envelope("workflow", "", [{"name": "Budget", "steps": []}])
        with (
            patch.object(eis, "Workflow", wf_cls),
            patch.object(eis.name_conflicts, "next_available_name", AsyncMock(side_effect=lambda name, taken: name)),
            patch.object(eis.workflow_service, "get_workflow", AsyncMock(return_value={"id": "w1", "name": "Budget (Imported)"})),
            patch("app.services.library_service.ensure_bookmark", ensure),
        ):
            await eis.import_workflow(data, "u1", team_id="team1")
        assert wf_cls.call_args.kwargs["team_id"] == "team1"
        ensure.assert_awaited_once()
        assert ensure.await_args.args[2] == "u1"
        assert ensure.await_args.kwargs.get("team_id") is None



class TestExportEmbedsOnlyWhatTheExporterCanOpen:
    """#1164: the extraction a step links is embedded only for an exporter
    who can open it, directly or through the workflow being exported."""

    @pytest.mark.asyncio
    async def test_a_refused_extraction_travels_as_a_bare_link_with_a_note(self):
        from types import SimpleNamespace

        with patch("app.services.export_import_service.SearchSet") as MockSS, \
             patch("app.services.access_control.get_search_set_linked_by_workflow", AsyncMock(return_value=None)) as linked:
            MockSS.find_one = AsyncMock(return_value=MagicMock(title="Private"))
            result = await _resolve_task_references(
                {"search_set_uuid": "ss-1"}, "Extraction", SimpleNamespace(user_id="u"), workflow_id="wf-1",
            )
        assert linked.await_args.args[1:] == (SimpleNamespace(user_id="u"), "wf-1")
        assert "_embedded_search_set" not in result
        assert result["search_set_uuid"] == "ss-1" and "_import_note" in result

    @pytest.mark.asyncio
    async def test_every_export_route_passes_the_exporter(self):
        """Embedding without a check is only for system exports (no user):
        each route that exports for a person passes them."""
        import inspect

        from app.routers import mgmt, workflows

        for module in (workflows, mgmt):
            src = inspect.getsource(module)
            for line in [ln for ln in src.splitlines() if "export_workflow(" in ln and "await" in ln]:
                assert line.rstrip().endswith("user)"), line
