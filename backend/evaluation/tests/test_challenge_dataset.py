import hashlib
import json

import pytest

from evaluation.resume_benchmark import DATA, load_data, manifest


@pytest.mark.parametrize("line_ending", [b"\n", b"\r\n"], ids=["LF", "CRLF"])
def test_frozen_challenge_splits_are_disjoint_and_references_are_valid(line_ending):
    root = DATA / "challenge_v2"
    frozen = json.loads((root / "split_manifest.json").read_text())
    ids = {}
    for split in ("dev", "test"):
        directory = root / split
        resumes, labels, jobs, queries, corpus = load_data(directory)
        ids[split] = {case["id"] for case in resumes}
        sources = {doc["source"]: doc["doc_type"] for doc in corpus}
        assert len(sources) == len(corpus)
        for pair in labels:
            rid, jid = pair.split(":")
            assert rid in ids[split] and jid in jobs
            assert labels[pair] in {"low", "medium", "high"}
        for query in queries:
            assert set(query["expected_sources"]) <= sources.keys()
            if query.get("doc_type"):
                assert all(
                    sources[source] == query["doc_type"]
                    for source in query["expected_sources"]
                )
        for filename, expected in frozen["sha256"][split].items():
            # Git may convert Windows CRLF to Linux LF. Verify both checkout
            # forms without ignoring any other changes to the frozen data.
            contents = (directory / filename).read_bytes().replace(b"\r\n", b"\n")
            checkout = contents.replace(b"\n", line_ending)
            assert (
                hashlib.sha256(checkout.replace(b"\r\n", b"\n")).hexdigest() == expected
            ), f"Frozen dataset changed: {split}/{filename}"
        assert "corpus.json" in manifest(directory)
    assert ids["dev"].isdisjoint(ids["test"])
    assert "human review pending" in frozen["labels_status"]
