from evals.guardrail_stress.run_all import _manager, run_phase4_ui


if __name__ == "__main__":
    results = run_phase4_ui(_manager())
    passed = sum(1 for r in results if r.passed)
    print(f"Phase 4 UI sessions: {passed}/{len(results)} passed")
