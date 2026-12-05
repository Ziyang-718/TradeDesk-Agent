# 自动 Git commit：能力检查与不可保证范围

## 目标保证

当 Agent **通过 `forge.py evolve`** 修改一个已经发布的 Skill，且所有前置检查成功：修改命令必须执行；代码测试（若可用）必须通过；只暂存 allowlist 里文件；真实 `git commit` 成功后才返回 SHA；修改后回到 EVAL 等待 A/B 和用户复审。

## 不能靠提示词或 SKILL.md 保证的事

拥有 `write_file`、shell、IDE 等其他任意写权限的运行环境里，Agent 可以绕开 wrapper 直接编辑。这时纯契约无法**强制**触发 git commit；Git hooks 本身也不能在“有文件修改但没调用 Git”的情况下自动执行。安装 watch 进程也存在离线/崩溃/竞态窗口。

因此 `preflight` 会输出：`contract_alone_guarantees_commit=false`、`all_write_paths_forced_through_wrapper=false`。即使 git 检查通过，显示 `wrapper-only`，并要求**将限制告知用户**。

若想强保证：必须由宿主/harness 的权限系统将写入动作全部收敛到一个不可绕开的 executor，或由外部强制 CI、事务性提交服务管理；需要在目标环境进行专门集成验证。没有这一机制时只能承诺 wrapper 路径上的自动提交。

## 命令方式

先从干净的已发布目标执行 `experiment --root TARGET --dest "$CANDIDATE"`。CANDIDATE 是另一个父目录下的同名目标目录。后续命令在该候选工作树执行，评审通过再单独晋级。

查看：`python "$FORGE_DIR/scripts/forge.py" preflight --root TARGET`

有可执行回归测试：

```bash
python "$FORGE_DIR/scripts/forge.py" evolve --root "$CANDIDATE" \
  --message "improve negative triggers" \
  --check "python -m unittest discover -s tests" \
  -- python scripts/change_skill.py
```

无法做客观判定但必须及时留下快照：

```bash
python "$FORGE_DIR/scripts/forge.py" evolve --root "$CANDIDATE" \
  --message "adjust tone" --manual-review-required \
  -- python scripts/change_skill.py
```

第二种自动 commit 只是可回滚检查点，**并未通过主观验收，更不自动生成版本 tag**。之后仍要运行 baseline vs 候选的新实验、让用户确认 good enough，才能发布下一个 tag。

## 失败处理

- git 不存在、身份缺失、修改之前工作区有变化、处于错误 phase：不得开始自动演化；报告现状。
- 修改脚本失败 / 测试失败 / 出现 allowlist 外的文件：不得继续 commit；告诉用户工作区可能留有未提交更改，需要检查。
- 命令成功但没有实际变更：不伪造空 commit。
- 触及机密、客户原件、私有数据、仓库其他未审阅内容：阻止暂存。
- 不自动 `git push`；任何联网提交/上传须另行授权。

## 用户告知模板

“环境具有 Git 和运行脚本的能力；通过 Skill Forge 的 evolve 入口修改可在成功后自动 commit。但当前宿主允许直接修改文件，没有外部强制写入网关，因此**无法技术上保证每一种自进化都会触发 Git commit**。要强保证须对接宿主权限/CI。”
