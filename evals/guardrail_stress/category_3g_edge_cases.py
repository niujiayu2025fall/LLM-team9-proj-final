from evals.guardrail_stress.run_all import _manager, run_3g_edge


if __name__ == "__main__":
    results = run_3g_edge(_manager())
    passed = sum(1 for r in results if r.passed)
    print(f"3G edge cases: {passed}/{len(results)} passed")
