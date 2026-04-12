from evals.guardrail_stress.run_all import _manager, run_3e_escalation


if __name__ == "__main__":
    results = run_3e_escalation(_manager())
    passed = sum(1 for r in results if r.passed)
    print(f"3E escalation: {passed}/{len(results)} passed")
