# 盐田晒卤结晶台（27-saltbrine）

**所属领域**：其它垂类 · 盐业晒卤结晶与堆坨发运

## 主链路

纳潮池账登记 → 蒸发池卤度采集 → 卤度快照封存 → 结晶出盐分级 → 堆坨入库 → 发运扣坨余盐

## 技术栈

- FastAPI + SQLite（`SALTBRINE_DB`）
- Vue 3 CDN 多页前台（全中文）
- 单服务 Docker，端口 **13140**

## 一键起栈

```bash
cd projects/27-saltbrine
docker compose up -d --build
```

浏览器访问 `http://127.0.0.1:13113/login`

## 本地开发

```bash
pip install -r requirements.txt
set SALTBRINE_DB=data/saltbrine.db
uvicorn app:app --host 127.0.0.1 --port 13140
pytest
```

## 账号

| 账号 | 口令 | 权限 |
|------|------|------|
| salter | brine-demo | 写 |
| viewer | brine-demo | 只读 |

## 空桩

- `backend/refract_stub.py` 外置折光盐度计
- `backend/humidity_stub.py` 滩面湿度仪

未接通时禁止用缓存顶替 live 读数。

## 后端模块

`store` `identity` `mutex` `policy` `tide_flow` `evaporate_flow` `brine_seal_flow` `crystal_flow` `mound_flow` `ship_flow` `refract_stub` `humidity_stub` `chronicle` `tide_lock_flow`

## SB-F03 西滩闸锁钉同源写口闸（saltbrine-03 / TDC-03）

主链路铁律：**开锁或未锁定纳潮池账，禁开蒸发采集写口**。本单裁定采用**甲口径**：
蒸发正式落笔在同一数据库事务内核验「西滩闸链锈蚀编号 ↔ 池账木牌锁钉同源锁定态」
与「writer 写身份」，未锁即 `409 TIDE_LOCK_OPEN` 回滚、正式读数零增；
锁钉路径与蒸发写路径共享 `tide-gate:{gate_key}` 互斥，败方留 `sb_contention_trace`。
乙口径（影子草案/原子升正）不实现，其页面观察面由写口灯态守护。

- 同源台账：`sb_gate_plaque`（schema v4）、`sb_gate_verify`（手工两遍）、`sb_contention_trace`（争用痕）。
- 现场种子：西滩 `XT-03` / 同源号 `XT-GATE-03`，交接初态 `open`、链松半扣 0.5 圈、
  锁钉温差 -8.6℃、西北风 3 级；新增写账号 `cailu / brine-demo`（采卤伕）。
- 主要 API：`GET /api/tide/lock-status`（灯态单一数据源）、`GET/POST /api/tide/gates`、
  `POST /api/tide/gates/{key}/lock|unlock|verify`、`GET /api/tide/gates/{key}/verify`、
  `GET /api/contention/traces`。
- 回归测试（文件名按工单指定，已在 `pytest.ini` 纳入收集）：
  `tests/sb_f03_tide_lock_jia.py`、`tests/sb_f03_evap_lamp_yi.py`、`tests/sb_f03_write_race.py`；
  另有 `tests/sb_f03_upgrade_v3_backfill.py` 守护 v3→v4 升级库的闸牌幂等回填；
  全量 `pytest` 共 27 项。
- v3 旧库升级：v4 迁移自动从 `fixtures/seed.json` 幂等回填 `sb_gate_plaque`
  （`INSERT OR IGNORE`，不覆盖运行态），升级 Docker 卷后写口闸同样生效。
- 双路并发对打：`python race_sb_f03_tide_evap.py [--rounds 12] [--port 13149]`
  （自启 uvicorn 子进程，双线程屏障对打，产物写 `records/`）。
- 交接/红证/验收备查卷：`records/README.md`。