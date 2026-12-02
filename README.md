# cc-seedtrial-lab · 种业田间试验审定台

**所属领域：其它垂类行业 · 子方向：种业审定与田间试验（非 Web3、非电力出清、非矿样化验、非跨链、非岸桥装卸）**

面向省级种业审定办公室的田间小区试验台：试验季排程 → 小区布设 → 性状记载 → DUS（特异性/一致性/稳定性）审查封存 → 正式审定证书落库。支持影子审定草案与争用锁。

## 一键起

```bash
docker compose up -d --build
# 浏览器 http://localhost:12720
```

开发回路（秒级）：

```bash
cd backend && python -c "from db import init_db; init_db()"
uvicorn app:app --app-dir . --reload --port 12720
pytest -q
```

默认账号：`dispatcher` / `seedtrial`（审定调度）、`observer` / `seedtrial`（只读）。

## 主链路骨架

未过 DUS 封存禁发正式审定证。正确性钉在落库路径：甲=封存校验与正式证同事务直写（失败则正式证表无新增）；乙=独立影子审定草案，升正前正式证零改动，齐套后服务端原子迁移。禁止把取舍写成「整笔拒写/回滚」状态机（平台会收进 H1，H3 空）。

### 关季态反转误放性状（seedtrial-bugfix-03，修包甲）

关季真态核验与正式性状写入处于同一 `BEGIN IMMEDIATE` 事务，并先占「关季性状互斥」占位键 `season_trait:{season_id}`（关季闸与性状写口共用，收口于 `db.py`）。关季则事务失败、`phenotype_records` 正式记载零增；并发落败方仅留「争用失败 / 关季拒记性状」审计痕，占位键随事务收尾摘除、零残留。不设独立影子性状匣（禁双轨），关季口禁旁门。试验季列表如实回报 `closed`，总览口径灯按跨表账实（关季内正式性状行数）核算，禁止前端硬塞假绿。并发压迫见 `race_st_b03_flip.py`（120 轮，>110）。

## 模块

- `trial_svc` 试验季与品种入试
- `plot_svc` 小区布设与重复
- `phenotype_svc` 性状记载
- `dus_svc` DUS 审查与封存
- `certificate_svc` 审定证书草案/升正/正式
- `locks_svc` 行级争用
- `audit_svc` 审计
- `stubs_molab` / `stubs_weather` 分子标记实验室与气象站空桩
