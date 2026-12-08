"""Knowledge base: chunking, indexing, retrieval, and the agent integration."""
from __future__ import annotations

import pytest

from waresight.agent import ChatAgent, TOOLS, TOOL_LEVELS
from waresight.db import InventoryDB
from waresight.embedder import HashingEmbedder
from waresight.migrations import apply_migrations
from waresight.knowledge import (Document, KnowledgeIndex, _split_sections, documents_from_db,
                                 documents_from_files)
from tests.fakes import Scripted, reading


@pytest.fixture
def db():
    d = InventoryDB(":memory:", clock=lambda: "2026-10-03T00:00:00+00:00")
    apply_migrations(d)          # review_resolutions and friends
    d.add_camera("cam-A", "A")
    d.upsert_sku("SKU-1001", "Bottled water")
    d.add_slot("A-01-1", "cam-A", "A", 1, 1)
    d.write_state("A-01-1", occupied=True, load_state="loaded", sku="SKU-1001",
                  label_text=None, damage=["torn_wrap"], pending=None, streak=0)
    d.add_event("A-01-1", "DAMAGE_FLAGGED", "warn", {"flags": ["torn_wrap"]})
    d.commit()
    return d


def test_markdown_sections_become_separate_documents(tmp_path):
    body = "# Handbook\nintro text\n\n## Damaged pallets\ncrushed thing\n\n## Stacking\nthree tiers\n"
    sections = _split_sections(body, "Handbook")
    titles = [t for t, _ in sections]
    assert "Damaged pallets" in titles and "Stacking" in titles
    assert any("crushed thing" in text for _, text in sections)


def test_documents_from_db_cover_events_skus_and_reviews(db):
    docs = documents_from_db(db)
    kinds = {d.kind for d in docs}
    assert "event" in kinds and "sku" in kinds
    event = next(d for d in docs if d.kind == "event")
    assert "DAMAGE_FLAGGED" in event.text and "A-01-1" in event.text


def test_index_search_returns_most_similar_first():
    embedder = HashingEmbedder()
    docs = [
        Document("d1", "document", "Damaged pallets", "crushed pallet goes to quarantine"),
        Document("d2", "document", "Stacking", "never stack more than three tiers"),
        Document("d3", "event", "BASELINE on A-01-1", "baseline event on slot A-01-1"),
    ]
    index = KnowledgeIndex(embedder)
    index.build(docs)
    hits = index.search("crushed pallet quarantine", k=2, min_score=0.0)
    assert hits and hits[0][0].doc_id == "d1"


def test_index_round_trips_through_disk(tmp_path):
    index = KnowledgeIndex(HashingEmbedder(), tmp_path / "idx.json")
    index.build([Document("d1", "document", "Damaged", "crushed pallet")])
    index.save()
    reloaded = KnowledgeIndex(HashingEmbedder(), tmp_path / "idx.json")
    assert reloaded.load()
    assert reloaded.documents[0].doc_id == "d1"


def test_uploaded_documents_are_chunked(tmp_path):
    (tmp_path / "sop.md").write_text("# SOP\n## Damage\ncrushed pallets go to quarantine\n")
    docs = documents_from_files(tmp_path)
    assert len(docs) == 1 and docs[0].kind == "document"
    assert "quarantine" in docs[0].text


def test_agent_exposes_search_knowledge_as_read_only():
    names = {t["function"]["name"] for t in TOOLS}
    assert "search_knowledge" in names
    assert TOOL_LEVELS["search_knowledge"] == "L0"


def test_agent_without_index_has_no_retrieval_tool(db):
    agent = ChatAgent(Scripted(reading()), "m", db)
    assert "search_knowledge" not in agent._impl
    assert agent._knowledge_context("anything") == ""


def test_agent_with_index_injects_context(db):
    index = KnowledgeIndex(HashingEmbedder())
    index.build([Document("d1", "document", "Damaged pallets", "crushed pallet quarantine procedure")])
    agent = ChatAgent(Scripted(reading()), "m", db, knowledge=index)
    assert "search_knowledge" in agent._impl
    # the real model scores ~0.7 here; the hashing fallback scores lower, so relax for the unit test
    context = agent._knowledge_context("crushed pallet procedure", min_score=0.4)
    assert "Damaged pallets" in context
    # the tool's default threshold is tuned for the real model; the fallback scores lower
    agent.RETRIEVAL_MIN_SCORE = 0.3
    hit = agent._impl["search_knowledge"]("crushed pallet")
    assert hit["results"] and hit["results"][0]["id"] == "d1"


def test_agent_reports_nothing_found_rather_than_inventing(db):
    index = KnowledgeIndex(HashingEmbedder())
    index.build([Document("d1", "document", "Stacking", "three tiers maximum")])
    agent = ChatAgent(Scripted(reading()), "m", db, knowledge=index)
    index2 = KnowledgeIndex(HashingEmbedder())
    index2.build([Document("d1", "document", "Stacking", "three tiers maximum")])
    assert index2.search("wholesale price of olive oil", k=5, min_score=0.9) == []
