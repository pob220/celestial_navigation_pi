#!/usr/bin/env python3
"""Check release graph invariants after parsing YAML aliases.

From weather_routing_pi's ci/check-publication-config.py, for this template's
master release workflow ("release"). The build jobs come from .circleci/config.yml
itself (ci/circleci_jobs.py: every job with a deploy-code step); there is no
other list of them.
"""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from circleci_jobs import build_jobs, load, workflow_jobs  # noqa: E402

CONTEXT = "opencpn-plugins-pr"
PREVIEW = "build-msvc-wx34-win64"
MASTER_ONLY = {"branches": {"only": "master"}}
RELEASE_TAIL = ("publication-contracts", "publication-preflight", "stage-publication",
                "catalogue-precheck", "hold-for-publication-approval", "publish-reviewed",
                "catalogue-pr-dry-run", "catalogue-pr-auto")


def check(path):
    config = load(path)
    defaults = {name: value["default"] for name, value in config["parameters"].items()}
    assert defaults["catalogue_fork"].lower() != "opencpn/plugins"
    assert defaults["catalogue_base"] == "master"
    # A default for "only" would replace every normal workflow, the release too.
    assert defaults["only"] == "", 'the "only" parameter must default to "" (set it when triggering)'

    jobs = workflow_jobs(config["workflows"]["release"])
    # Every job of the master release runs on master only.
    for name, options in jobs.items():
        assert options.get("filters") == MASTER_ONLY, f"{name} must run on master only"
    builds = build_jobs("release", config)
    assert builds, "the release workflow has no build jobs (jobs with a deploy-code step)"
    # Both Windows x64 hosts have the same catalogue target. Qualify the
    # preview alongside wx33, with no staging step or publication dependency.
    preview = config["jobs"][PREVIEW]
    assert str(preview["environment"]["WX_VER"]) == "34"
    assert str(config["jobs"]["build-msvc-wx33-win64"]["environment"]["WX_VER"]) == "33"
    assert "build-msvc-wx33-win64" in builds and PREVIEW not in builds
    assert [next(iter(step)) if isinstance(step, dict) else step for step in preview["steps"]] == [
        "skip-unless-selected", "checkout", "run", "store_artifacts"]
    for workflow in ("release", "build_all", "tagged", "selected"):
        entries = workflow_jobs(config["workflows"][workflow])
        assert entries[PREVIEW] == dict(entries["build-msvc-wx33-win64"], job=PREVIEW)
        assert all(PREVIEW not in job.get("requires", []) for job in entries.values())
    all_builds = builds | {PREVIEW}
    assert set(jobs) == all_builds | set(RELEASE_TAIL), (
        f"unexpected release jobs: {sorted(set(jobs) - all_builds - set(RELEASE_TAIL))}")
    # Staging waits for every build, the contracts and the preflight.
    assert set(jobs["stage-publication"]["requires"]) == builds | {
        "publication-contracts", "publication-preflight"}
    # The catalogue is checked before the approval too, without a token,
    # so a catalogue problem stops the release before the upload.
    assert jobs["catalogue-precheck"]["requires"] == ["stage-publication"]
    assert jobs["hold-for-publication-approval"]["type"] == "approval"
    assert jobs["hold-for-publication-approval"]["requires"] == [
        "stage-publication", "catalogue-precheck"]
    assert jobs["publish-reviewed"]["requires"] == ["hold-for-publication-approval"]
    # Phase 1 always follows a publish and never sees a GitHub token.
    assert jobs["catalogue-pr-dry-run"]["requires"] == ["publish-reviewed"]
    # The one approval also opens the upstream PR, after the upload and dry run.
    auto = dict(jobs["catalogue-pr-auto"])
    auto.pop("filters")
    assert auto == {"job": "catalogue-pr-push", "name": "catalogue-pr-auto", "phase": "upstream",
                    "context": CONTEXT, "requires": ["catalogue-pr-dry-run"]}
    # Only the PR push job, after the approval, holds the GitHub token context.
    for name, options in jobs.items():
        if name != "catalogue-pr-auto":
            assert "context" not in options, f"{name} must not have a context"
    for workflow_name, workflow in config["workflows"].items():
        if workflow_name == "release" or not isinstance(workflow, dict):
            continue
        for name, options in workflow_jobs(workflow).items():
            assert options.get("context") != CONTEXT, f"{workflow_name}/{name} must not use {CONTEXT}"
    # The alpha and beta workflows build exactly the same jobs as the release, and
    # their staging waits for all of them.
    for workflow_name in ("build_all", "tagged"):
        other_builds = build_jobs(workflow_name, config)
        assert other_builds == builds, (
            f"{workflow_name} builds differ from the release: {sorted(other_builds ^ builds)}")
        other = workflow_jobs(config["workflows"][workflow_name])
        assert set(other["publication-stage"]["requires"]) == builds, (
            f"{workflow_name}/publication-stage does not wait for every build")
    # The test workflow ("only" parameter) builds only: no staging, upload or release.
    selected = workflow_jobs(config["workflows"]["selected"])
    assert set(selected) == all_builds, f"selected builds differ: {sorted(set(selected) ^ all_builds)}"
    # Every build can be skipped by the "only" parameter, as its first step.
    for job in {options["job"] for name, options in jobs.items() if name in builds}:
        assert config["jobs"][job]["steps"][0] == "skip-unless-selected", f"{job} must start with skip-unless-selected"
    # The precheck must not replace the reviewed dry run the PR push compares to.
    assert not any("persist_to_workspace" in step for step in config["jobs"]["catalogue-precheck"]["steps"]
                   if isinstance(step, dict))
    print(f"Release graph, approval and catalogue PR gates verified; "
          f"{len(builds)} catalogue builds and one Windows preview in every workflow")


if __name__ == "__main__":
    check(Path(".circleci/config.yml"))
