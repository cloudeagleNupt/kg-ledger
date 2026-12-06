"""AMLSim 大规模评测：IBM 官方样本（2 万账户 / 12 万交易）上的三方对比。

    python run_amlsim_eval.py [llm_sample]

离线时纯 LLM 臂为模拟（金额不在其阈值口径内，仅供参考）；
设 AML_LLM_API_KEY 后评真实模型。结果 -> outputs/amlsim_eval.json
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))

from aml.amlsim_eval import run_amlsim_eval  # noqa: E402


def _row(name: str, m: dict) -> str:
    return (f"  {name:<22}TP={m['tp']:<5}FP={m['fp']:<5}FN={m['fn']:<5}"
            f"precision={m['precision']:.1%} recall={m['recall']:.1%} F1={m['f1']:.1%}")


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if len(sys.argv) > 1 and sys.argv[1] == "tune":
        from aml.amlsim_eval import tune_r6
        r = tune_r6()
        print(f"R6 调优（全量数据，开发/测试对半分割）\n")
        b, t = r["baseline_dev"], r["baseline_test"]
        print(f"基线(k={r['baseline_params']['k']},window={r['baseline_params']['window']},feeder=0): "
              f"dev F1={b['f1']:.1%} | test p={t['precision']:.1%} r={t['recall']:.1%}")
        bp = r["best_params"]
        bd, bt = r["best_dev"], r["best_test"]
        print(f"最优(k={bp['k']},window={bp['window']},feeder={bp['feeder_frac']}): "
              f"dev F1={bd['f1']:.1%} | test p={bt['precision']:.1%} r={bt['recall']:.1%} F1={bt['f1']:.1%}")
        print(f"\n结果已写入: {ROOT / 'outputs' / 'amlsim_r6_tuning.json'}")
        return
    sample = int(sys.argv[1]) if len(sys.argv) > 1 else 200
    quota = int(sys.argv[2]) if len(sys.argv) > 2 else 2_000
    r = run_amlsim_eval(llm_sample_per_class=sample, normal_quota=quota)
    print(f"数据集：{r['dataset']} — {r['accounts']:,} 账户（{r['fraud']:,} fraud）/ {r['transactions']:,} 交易"
          f"（背景抽样 {quota}，fraud 全保留）")
    print(f"适用规则：{','.join(r['applicable_rules'])}（R1/R3/R4 不适用，见 note） · LLM 后端：{r['llm_backend']}\n")
    print(_row("传统金额阈值", r["traditional"]))
    for rid, pr in sorted(r["per_rule"].items()):
        print(_row(f"规则 {rid} 单独", pr["confusion"]))
    print(_row("本系统规则并集", r["rules_union"]))
    ls = r["llm_sample"]
    print(_row(f"纯 LLM(抽样{ls['n']})", ls["confusion"]))
    print(f"\n结果已写入: {ROOT / 'outputs' / 'amlsim_eval.json'}")


if __name__ == "__main__":
    main()
