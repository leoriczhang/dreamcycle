"""Semantic (embedding-based) duplication grading — no lexical token overlap."""

from __future__ import annotations

from dreamcycle.semantic import SemanticMatcher


def _fake_embedder(vectors: dict[str, list[float]]):
    """Return an embed_fn mapping known texts to fixed vectors (else zero)."""

    def embed(texts):
        return [vectors.get(t.strip(), [0.0, 0.0, 0.0]) for t in texts]

    return embed


def test_disabled_matcher_returns_unknown_not_lexical() -> None:
    """With no embedding backend, dedup must defer (unknown), never fall back."""
    matcher = SemanticMatcher(embed_fn=None)
    assert matcher.enabled is False
    result = matcher.assess("请假审批流程", {"viking://u/a.md": "请假审批流程"})
    assert result["verdict"] == "unknown"


def test_semantic_duplicate_detected_across_different_wording() -> None:
    """Same meaning, different surface tokens -> merge (token overlap would miss)."""
    cand = "上线步骤"
    existing_text = "部署流程"
    matcher = SemanticMatcher(
        embed_fn=_fake_embedder(
            {
                cand: [1.0, 0.0, 0.0],
                existing_text: [0.98, 0.02, 0.0],  # near-parallel => high cosine
            }
        ),
        merge_threshold=0.86,
        warn_threshold=0.72,
    )
    result = matcher.assess(cand, {"viking://u/deploy.md": existing_text})
    assert result["verdict"] == "merge"
    assert result["best_uri"].endswith("deploy.md")


def test_unrelated_meaning_is_distinct() -> None:
    matcher = SemanticMatcher(
        embed_fn=_fake_embedder(
            {"季度预算模型": [0.0, 1.0, 0.0], "请假审批流程": [1.0, 0.0, 0.0]}
        )
    )
    result = matcher.assess("季度预算模型", {"viking://u/leave.md": "请假审批流程"})
    assert result["verdict"] == "distinct"


def test_related_but_not_duplicate_warns() -> None:
    matcher = SemanticMatcher(
        embed_fn=_fake_embedder(
            {"canary 发布注意事项": [1.0, 0.6, 0.0], "部署流程": [1.0, 0.0, 0.0]}
        ),
        merge_threshold=0.95,
        warn_threshold=0.7,
    )
    result = matcher.assess("canary 发布注意事项", {"viking://u/deploy.md": "部署流程"})
    assert result["verdict"] == "warn"


def test_no_existing_docs_is_distinct() -> None:
    matcher = SemanticMatcher(embed_fn=_fake_embedder({}))
    assert matcher.assess("anything", {})["verdict"] == "distinct"
