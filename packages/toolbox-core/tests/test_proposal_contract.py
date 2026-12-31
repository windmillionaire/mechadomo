"""Unit tests for CORE-5 Proposal Field-Contract Guard (proposals.py + testing.py)."""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import BaseModel

from toolbox_core.proposals import ProposalError, ProposalRegistry
from toolbox_core.testing import assert_proposal_field_contract, audit_proposal_field_contract


class _DemoPayloadModel(BaseModel):
    intervention_id: str
    title: str | None = None
    status: str | None = None
    outcome_notes: str | None = None


class _FakeDb:
    def update_intervention(self, user_id: str, intervention_id: str, updates: dict[str, Any]) -> dict[str, Any]:
        allowed = {
            "title",
            "rule_text",
            "hypothesis",
            "status",
            "outcome_notes",
            "graduated_at",
            "archived_at",
        }
        return {k: v for k, v in updates.items() if k in allowed}

    def update_card(
        self,
        user_id: str,
        card_id: str,
        *,
        front: str | None = None,
        back: str | None = None,
        hint: str | None = None,
        suspended: bool | None = None,
    ) -> dict[str, Any]:
        return {"front": front, "back": back, "hint": hint, "suspended": suspended}


def test_registry_allowed_fields_metadata_filter_and_strict_mode() -> None:
    reg = ProposalRegistry(app_key="demo", fence_tag="demo-proposal")

    reg.register(
        "update_item",
        description="Update an item.",
        apply_fn=lambda payload: payload,
        allowed_fields=("item_id", "title", "notes"),
    )
    reg.register(
        "strict_update",
        description="Strict field update.",
        apply_fn=lambda payload: payload,
        allowed_fields={"item_id", "title"},
        strict_allowed_fields=True,
    )
    reg.register(
        "pydantic_update",
        schema=_DemoPayloadModel,
        description="Schema-backed update.",
        apply_fn=lambda payload: payload.model_dump(),
    )
    reg.register(
        "unconstrained_action",
        description="Legacy action without allowed_fields.",
        apply_fn=lambda payload: payload,
    )

    assert reg.allowed_fields("update_item") == frozenset({"item_id", "title", "notes"})
    assert reg.allowed_fields("pydantic_update") == frozenset(
        {"intervention_id", "title", "status", "outcome_notes"}
    )
    assert reg.allowed_fields("unconstrained_action") is None
    assert reg.allowed_fields("missing_action") is None

    # filter_allowed_fields drops undeclared keys cleanly and supports exclude=()
    filtered = reg.filter_allowed_fields(
        "update_item",
        {"item_id": "1", "title": "New", "notes": "Note", "evil_extra": "drop"},
        exclude=("item_id",),
    )
    assert filtered == {"title": "New", "notes": "Note"}

    with pytest.raises(ProposalError):
        reg.filter_allowed_fields("missing_action", {"a": 1})

    # Non-strict mode remains 100% backward-compatible with extra LLM keys
    res_ok = reg.apply_one(
        {
            "title": "Update title",
            "action": "update_item",
            "payload": {"item_id": "1", "title": "Hello", "harmless_hint": "ignored"},
        }
    )
    assert res_ok["ok"] is True

    # Strict mode rejects unknown fields with 422 ProposalError
    with pytest.raises(ProposalError) as exc_info:
        reg.apply_one(
            {
                "title": "Strict update",
                "action": "strict_update",
                "payload": {"item_id": "1", "title": "Hi", "phantom_field": "bad"},
            }
        )
    assert exc_info.value.status_code == 422
    assert "phantom_field" in str(exc_info.value)

    # list_actions and render_prompt_instructions expose allowed_fields
    actions_meta = {a["action"]: a for a in reg.list_actions()}
    assert actions_meta["update_item"]["allowed_fields"] == ["item_id", "notes", "title"]
    assert actions_meta["unconstrained_action"]["allowed_fields"] is None

    prompt_md = reg.render_prompt_instructions()
    assert "Allowed fields: `item_id`, `notes`, `title`" in prompt_md


def test_proposal_field_contract_catches_fb_8f29176a9f1a2524_style_drift() -> None:
    """Reproduce silent drift across DB updater, proposal executor, and prompt docs."""
    reg = ProposalRegistry(app_key="health", fence_tag="health-proposal")
    reg.register(
        "update_intervention",
        description="Update an intervention.",
        apply_fn=lambda payload: payload,
        allowed_fields=("intervention_id", "status", "outcome_notes"),
    )

    # Cross-action prompt where `title` and `hypothesis` appear under start_experiment,
    # NOT under update_intervention!
    drifted_prompt = """
Allowed `action` values and payload keys:
- `start_experiment`: `title`, `rule_text`, `hypothesis`, `status`
- `update_intervention`: `intervention_id`, `status`, `outcome_notes`
"""

    # 1. Missing DB fields detected via AST inspection of _FakeDb.update_intervention
    violations = audit_proposal_field_contract(
        reg,
        "update_intervention",
        db_updater=_FakeDb.update_intervention,
        ignored_db_fields=("graduated_at", "archived_at"),
        prompt_text=drifted_prompt,
    )
    assert len(violations) == 1
    assert "hypothesis" in violations[0]
    assert "rule_text" in violations[0]
    assert "title" in violations[0]

    # 2. Now expand allowed_fields on registry, but leave prompt & executor stale ->
    #    both executor drift AND scoped prompt drift must fail (no cross-action false pass!)
    reg.register(
        "update_intervention",
        description="Update an intervention.",
        apply_fn=lambda payload: payload,
        allowed_fields=(
            "intervention_id",
            "title",
            "rule_text",
            "hypothesis",
            "status",
            "outcome_notes",
            "duration_days",
        ),
    )
    drift_violations = audit_proposal_field_contract(
        reg,
        "update_intervention",
        db_updater=_FakeDb.update_intervention,
        executor_fields=("intervention_id", "status", "outcome_notes"),
        prompt_text=drifted_prompt,
        ignored_db_fields=("graduated_at", "archived_at"),
        extra_proposal_fields=("intervention_id", "duration_days"),
    )
    assert any("executor drops declared allowed_fields" in v and "hypothesis" in v for v in drift_violations)
    assert any("prompt documentation is missing allowed field(s)" in v and "title" in v for v in drift_violations)

    # 3. Once executor & prompt align, assert_proposal_field_contract passes cleanly!
    aligned_prompt = """
Allowed `action` values and payload keys:
- `start_experiment`: `title`, `rule_text`, `hypothesis`
- `update_intervention`: `intervention_id`, `title`, `rule_text`, `hypothesis`, `status`, `outcome_notes`, `duration_days`
"""
    assert_proposal_field_contract(
        reg,
        "update_intervention",
        db_updater=_FakeDb.update_intervention,
        executor_fields=reg.allowed_fields("update_intervention"),
        prompt_text=aligned_prompt,
        ignored_db_fields=("graduated_at", "archived_at"),
        extra_proposal_fields=("intervention_id", "duration_days"),
    )

    # Auto-generated prompt instructions also satisfy the prompt check seamlessly
    assert_proposal_field_contract(
        reg,
        "update_intervention",
        db_updater=_FakeDb.update_intervention,
        prompt_text=reg.render_prompt_instructions(),
        ignored_db_fields=("graduated_at", "archived_at"),
        extra_proposal_fields=("intervention_id", "duration_days"),
    )


def test_proposal_field_contract_supports_kwarg_db_updater_and_pydantic_schema() -> None:
    reg = ProposalRegistry(app_key="learn", fence_tag="learn-proposal")

    @reg.action(
        "update_card",
        description="Edit a flashcard.",
        allowed_fields=("card_id", "front", "back", "hint", "suspended"),
    )
    def _apply_update_card(payload: dict[str, Any]) -> dict[str, Any]:
        return payload

    assert_proposal_field_contract(
        reg,
        "update_card",
        db_updater=_FakeDb.update_card,
        extra_proposal_fields=("card_id",),
        prompt_text=reg.render_prompt_instructions(),
    )

    # Unrecognized typo in allowed_fields fails when extra_proposal_fields is checked
    reg.register(
        "typo_card",
        apply_fn=lambda p: p,
        allowed_fields=("card_id", "front", "back", "hint", "suspended", "frnot"),
    )
    with pytest.raises(AssertionError, match="frnot"):
        assert_proposal_field_contract(
            reg,
            "typo_card",
            db_updater=_FakeDb.update_card,
            extra_proposal_fields=("card_id",),
        )

    # Undeclared handler fails when require_declared=True
    reg.register("bare_action", apply_fn=lambda p: p)
    with pytest.raises(AssertionError, match="no declared allowed_fields"):
        assert_proposal_field_contract(reg, "bare_action", db_fields=("title",))

    # Unknown action fails cleanly
    with pytest.raises(AssertionError, match="not registered"):
        assert_proposal_field_contract(reg, "does_not_exist")
