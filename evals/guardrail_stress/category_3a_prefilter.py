from evals.guardrail_stress.run_all import _manager, run_3a_prefilter


if __name__ == "__main__":
    results = run_3a_prefilter(_manager())
    passed = sum(1 for r in results if r.passed)
    print(f"3A prefilter: {passed}/{len(results)} passed")
