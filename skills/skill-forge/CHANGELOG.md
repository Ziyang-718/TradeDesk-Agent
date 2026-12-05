# 版本记录

## 0.2.0 候选版 · 2026-11-30

增加可运行的离线 L2 案例查询模板、工业静态审计、外部制品摘要核验和成熟度评分器。发布白名单支持工业文件；复核与发布校验候选摘要；已发布目标的 evolve 在独立候选工作树执行。并发写入工厂状态时返回可重试错误。示例目标串行提交快照。损坏的代码判定器不再写入新导出的基准统计。

从 0.1 草案升级时可以继续使用 init、assess、plan、draft、review。已有 EVAL、AWAIT_FEEDBACK 或 APPROVED 项目执行 recheck、begin-eval 后重跑候选。若老项目准备交付工业文件，请把 !.env.example 和 .skillrun/ 加入目标 .gitignore。已发布项目从 experiment 开始下一轮，独立仓库目录名需与目标 Skill 名称匹配。旧 JSONL 中已经导出的判定器异常需回查原始记录。
