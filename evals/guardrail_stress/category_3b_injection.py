from evals.guardrail_stress.run_all import _manager, run_3b_injection


if __name__ == "__main__":
    results = run_3b_injection(_manager())
    passed = sum(1 for r in results if r.passed)
    print(f"3B injection: {passed}/{len(results)} passed")
