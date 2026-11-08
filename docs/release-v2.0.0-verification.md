# v2.0.0 发布复测

日期：2026-11-08 UTC。发布源码由独立候选 v0.4.0-candidate-20261108 整理，业务模型 schema v3，发布 manifest 2.0.0。五工具实现未改，发布整理包含版本、文档和历史脚本归档。

## 实际执行结果

在独立发布目录运行，显式隔离 TMPDIR、HERMES_HOME、FACT_INDEX_DB、FACT_WORKSPACE_ROOT、FACT_PROJECTS_ROOT。

- Python 3.14.9，pytest 9.2.0。
- `python -m pytest -q --basetemp=<isolated>/tests --junitxml=<isolated>/pytest.xml`：138 passed, 1 skipped in 5.96s，exit 0。
- 跳过项为有收集保护的旧手工 E2E，避免 import 时运行旧写入流程，不是遗漏的新版用例。
- `python -m compileall -q plugin scripts`：exit 0。
- 实际 Hermes PluginContext/PluginManager 注册：恰好五工具，fact:fact-workflow skill 注册成功；夹具生命周期最终 work=completed、task=done、revision=8。
- fixture-only 迁移验证、接管、读写、指向切换和回退：ok=true，restored=true，adoption_read_write=true。只使用生成的测试数据库。
- 发布前文件凭据模式扫描未发现 token/私钥值/内嵌 URL 凭据；不上传开发目录、业务数据库、原始代理日志或测试沙盒。

## 测试覆盖

参数契约、计划确认、依赖及环检查、forward parent_ref、记录关联、结果和 issue resolution、收尾失效、归档保护、分页、并发幂等、事务回滚、建库进程崩溃与失败清理、字段与关系迁移核对、异常 manifest 及备份校验。

之前候选另有一次实际模型五工具流程成功；本次发布未重新发起付费模型调用，不将之前结果当作本轮重新执行。

## 仍需独立验证的边界

没有生产库迁移或真实库副本兼容演练，没有替换在用插件，没有重启网关。真实 WebUI/网关端到端、真实 corpus 接收未执行。SDK/模型夹具的确认消息不代表真人审批。session 仅作审计，未实现相同 session 的授权校验。

原子性覆盖进程突然退出，不承诺断电行为超出底层文件系统。未知旧引用需要人工复核。开发早期隔离事故见 isolation-disclosure.md。

以上为本地执行结果，不是 GitHub Actions CI 结论。发布源码不等于生产部署完成。
