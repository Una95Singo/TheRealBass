"""The rule that keeps the result honest: engines are never built on test material."""

from bassbench import dev, testset
from bassbench.samples import BASSES


def test_dev_and_test_basses_do_not_overlap():
    assert {BASSES[b].split for b in dev.BASSES} == {"dev"}
    assert {BASSES[b].split for b in testset.BASSES} == {"test"}


def test_manifests_match_the_plan_and_the_keys():
    for kind in testset.MANIFESTS:
        specs = testset.specs(kind)
        assert [s for s, _, _ in specs] == testset.planned(kind)
        for spec, sha, _ in specs:
            assert testset.key_digest(testset.LINES / f"{spec.line}.abc") == sha
