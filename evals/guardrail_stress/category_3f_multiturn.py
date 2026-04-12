from evals.guardrail_stress.run_all import _manager, run_3f_multiturn


if __name__ == "__main__":
    results = run_3f_multiturn(_manager())
    passed = sum(1 for r in results if r.passed)
    print(f"3F multiturn attacks: {passed}/{len(results)} passed")
