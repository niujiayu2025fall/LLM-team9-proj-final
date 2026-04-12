from evals.guardrail_stress.run_all import _manager, run_3d_deflection


if __name__ == "__main__":
    results = run_3d_deflection(_manager())
    passed = sum(1 for r in results if r.passed)
    print(f"3D deflection: {passed}/{len(results)} passed")
