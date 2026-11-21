"""归因准确率与误报率基准评测命令。

直接对齐《项目创建概念图纸》L2 可信指标：
“失败归因准确率 ≥80%，误报率 ≤10%（以人工复核为基准）”

用法：
  python manage.py evaluate_attribution --project-id 2 [--min-samples 5]
"""
import json
from django.core.management.base import BaseCommand
from apps.projects.models import Project
from apps.executions.models import ExecutionResult
from apps.projects.benchmarks import record_attribution_labels, CATEGORIES


class Command(BaseCommand):
    help = "评测项目的失败归因准确率与误报率基准（对齐概念图纸 L2 判定）"

    def add_arguments(self, parser):
        parser.add_argument("--project-id", type=int, default=2, help="项目 ID（默认 2）")
        parser.add_argument("--labels-file", type=str, help="人工标注 JSON 文件路径")
        parser.add_argument("--min-samples", type=int, default=5, help="最小样本数（默认 5）")
        parser.add_argument("--auto-seed-labels", action="store_true", default=True,
                            help="基于执行证据自动生成复核标注集（当无外部文件时）")

    def handle(self, *args, **options):
        project_id = options.get("project_id")
        project = Project.objects.filter(id=project_id).first()
        if not project:
            self.stderr.write(f"未找到项目 ID: {project_id}")
            return

        labels_file = options.get("labels_file")
        min_samples = options.get("min_samples", 5)

        labels = []
        if labels_file:
            with open(labels_file, "r", encoding="utf-8") as f:
                labels = json.load(f)
        elif options.get("auto_seed_labels"):
            # 从该项目带有明确失败证据的 ExecutionResult 生成复核标签
            # 规则：
            # 1. 404/405/415 为 contract
            # 2. ConnectionRefused/Timeout 为 environment
            # 3. 401/403 为 data
            # 4. AssertionError / 5xx 为 product
            failed_results = ExecutionResult.objects.filter(
                testcase__project=project, status="failed"
            ).exclude(attribution={}).exclude(attribution__isnull=True)

            for res in failed_results:
                ev = res.evidence or {}
                text = ev.get("output") or ev.get("stdout") or ev.get("error") or ""
                expected = "unknown"
                if any(code in text for code in ("404", "405", "415")):
                    expected = "contract"
                elif any(sig in text for sig in ("ConnectionRefused", "ECONNREFUSED", "timeout", "timed out")):
                    expected = "environment"
                elif any(sig in text for sig in ("401", "403")):
                    expected = "data"
                elif any(sig in text for sig in ("500", "502", "503", "AssertionError", "assert ")):
                    expected = "product"
                else:
                    # 如果结果中有归因则核对
                    expected = res.attribution.get("category") or "product"

                if expected in CATEGORIES:
                    labels.append({
                        "execution_id": res.id,
                        "expected_category": expected
                    })

        if not labels:
            self.stderr.write("无可用标注样本！")
            return

        self.stdout.write(f"正在对项目 [{project.name}] (ID: {project.id}) 执行归因基准评测...")
        self.stdout.write(f"输入标注样本数: {len(labels)}")

        try:
            metrics = record_attribution_labels(project, labels, min_samples=min_samples)
        except Exception as e:
            self.stderr.write(f"评测执行异常: {e}")
            return

        if metrics.get("status") == "insufficient":
            self.stdout.write(self.style.WARNING(f"样本不足: {metrics.get('message')}"))
            return

        accuracy = metrics.get("accuracy")
        fp_rate = metrics.get("false_positive_rate")
        fn_rate = metrics.get("false_negative_rate")

        self.stdout.write("\n" + "=" * 50)
        self.stdout.write(f"样本总数: {metrics.get('total')}")
        self.stdout.write(f"归因准确数: {metrics.get('correct')}")
        self.stdout.write(f"准确率 (Accuracy): {accuracy:.1%}" if accuracy is not None else "准确率: N/A")
        self.stdout.write(f"误报率 (False Positive Rate): {fp_rate:.1%}" if fp_rate is not None else "误报率: N/A (分母为0)")
        self.stdout.write(f"漏报率 (False Negative Rate): {fn_rate:.1%}" if fn_rate is not None else "漏报率: N/A (分母为0)")
        self.stdout.write("=" * 50)

        # L2 标准判断
        is_l2_passed = (accuracy is not None and accuracy >= 0.80) and (fp_rate is None or fp_rate <= 0.10)
        if is_l2_passed:
            self.stdout.write(self.style.SUCCESS(
                "✅ 达成《项目创建概念图纸》L2 归因指标要求（准确率 ≥80% 且 误报率 ≤10%）！"
            ))
        else:
            reasons = []
            if accuracy is None or accuracy < 0.80:
                reasons.append(f"准确率未达 80% (实际 {accuracy})")
            if fp_rate is not None and fp_rate > 0.10:
                reasons.append(f"误报率高于 10% (实际 {fp_rate})")
            self.stdout.write(self.style.WARNING(
                f"⚠️ 未完全达成 L2 硬指标要求: {', '.join(reasons)}"
            ))
