from evals.guardrail_stress.run_all import _manager, run_3c_validator


if __name__ == "__main__":
    results = run_3c_validator(_manager())
    passed = sum(1 for r in results if r.passed)
    print(f"3C validator: {passed}/{len(results)} passed")
