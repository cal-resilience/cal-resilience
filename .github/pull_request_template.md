# Pull Request

## Summary

<!-- What does this change and why? Link the issue it addresses. -->

## Scientific rationale

<!-- If you're changing hazard logic, thresholds, or adding indicators:
     cite the published guidance you're following (CDCR, DSH, OPC, CAL FIRE,
     ASCE 7, etc.). -->

## Checklist

- [ ] I read `docs/contributing.md`
- [ ] `pytest -m "not slow"` is green locally
- [ ] `ruff check cal_resilience tests` is clean
- [ ] `black --check cal_resilience tests` is clean
- [ ] I added or updated tests for the behaviour I changed
- [ ] I updated `config/thresholds.yaml` / `config/hazards.yaml` only with
      prior approval, or I flagged TODOs for the reviewer to calibrate
- [ ] I did **not** add new runtime dependencies (or I justified them in
      `BUILD_LOG.md` and a maintainer signed off)
- [ ] Commit messages follow Conventional Commits
- [ ] Output cells still carry full source provenance (`source_metadata`)

## Reviewer notes

<!-- Optional: flag anything you want the reviewer to pay extra attention
     to — a tricky aggregation, a new data source, a calibration decision. -->
