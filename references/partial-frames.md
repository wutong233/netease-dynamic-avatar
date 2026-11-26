# 部分更新帧：小圆形头像「块状上下抽搐」的真实原因

> 这份文档记录的是把一个能用的动态头像**调到不抽搐**的全过程。
> 如果你的头像「点开大图正常、小圆形头像抽搐」，基本就是这里说的第二种症状。

## 症状对照

| 症状 | 观感 | 根因 | 位置 |
|---|---|---|---|
| A. 抽帧过度 | 隔很久跳一格，动作不连贯 | 帧率降到 4fps 以下 | 时间维度 |
| B. 部分更新帧 | **块状、一条一条上下错位**，尤其小头像 | ANMF 矩形小于画布 + alpha 混合 | 空间维度 |

两种都会被描述成「抽搐」，但修法完全相反：A 要**加帧**，B 要**改结构**。
先分清是哪个，别在错误的维度上折腾。

## 一句话结论

libwebp 默认把每帧只存「相对上一帧发生变化的区域」（部分更新帧，ANMF 矩形小于画布），
靠 alpha 混合叠回保留的画布。浏览器播放原图没问题；但网易云给 `?param=60y60` 这类
小尺寸做**服务端二次缩放**时合成不了这些矩形——把每条横带单独缩放再贴回，
条带的偏移和高度算错，就表现为块状上下抽搐。**用 `kmin=kmax=1` 强制每帧完整关键帧即可根治。**

## 实测证据

出问题的文件（240×240、120 帧、50ms/帧）：

```
VP8X flags=0x12  alpha=1  canvas=240x240
ANMF 帧数 = 120
矩形分布: (0,0,240,240) × 81      ← 全画布
          (0,18,240,222) × 19     ← 横带：从 y=18 开始，高 222
          (0,2,240,238)   × 7
          (0,20,240,220)  × 6     ← 共 7 种矩形，39 帧不是全画布
blend  = alpha-blend × 120
dispose= background × 25 / none × 95
```

复现方式：模拟「不知道 ANMF 矩形、把每帧当独立图缩放后贴回」的笨缩放器，
与正确合成后的同尺寸结果逐帧比对。

| 文件 | 部分帧 | 出错帧数 | 最大偏差 |
|---|---|---|---|
| 默认编码（minimize 帧矩形） | 39/120 | **95/120** | 33.7/255 |
| 全关键帧 + 无 alpha | 0/120 | **0/120** | 0.0/255 |

33.7/255 的偏差在人脸上就是肉眼可见的错位，且每帧错的方向不同——所以看起来「抽」。

## 为什么大图不动、小图抽

两条渲染路径：

- **详情页 / 点开看大图**：拿原始 WebP 交给完整解码器，按 ANMF 规范做合成 → 正确
- **列表 / 消息 / 播放页小头像**：请求 `?param=60y60`，服务端另生成一份缩小版，
  其缩放器把每个 ANMF 矩形当成独立图片处理 → 错位

所以只要看到「大图正常、小图抽」，就不要再怀疑帧率、质量、帧数了，去看结构。

## 修复

```python
frames[0].save(
    dst, "WEBP", save_all=True, append_images=frames[1:],
    duration=durations, loop=0, quality=72, method=4,
    kmin=1, kmax=1,      # 每帧强制关键帧（关键）
)
```

配套两点：

1. **输出 RGB，不要 alpha**：`alpha=0` 的 canvas 让缩放器没有混合路径可走
2. **（可选）ANMF 标志字节归零**：`blend=alpha-blend / dispose=none`，
   消除 `dispose=background` 在实现不完整的渲染器上的边角情况

代价：体积涨 30%~40%（1.02 MB → 1.36 MB，120 帧 × 240px × q72）。
离 5 MB 硬限制还有大量余量，这个代价可以接受。

## 反例：`minimize_size=True` 不是那个意思

Pillow 暴露了 `minimize_size` 参数，名字看着像「少用帧矩形」，实际含义是
**最小化输出体积**，会把帧切得更碎。实测同样素材：`minimize_size=True` →
仅 69/120 帧是全画布，比默认还糟。**要的是 `kmin=kmax=1`。**

## 验证：不要只数 ANMF

帧数正确但结构坏掉时，画面依然抽。必须同时看：

- `部分帧 = 0`
- `canvas alpha = 0`
- **每个尺寸都要看**：`?param=180y180`、`?param=140y140`、`?param=60y60`

工具：

```bash
python scripts/inspect_animated_webp.py avatar.webp
```

浏览器端用 `scripts/set_dynamic_avatar.js` 的回读日志，它会逐尺寸打印
`帧 / 画布 / alpha / 部分帧 / 时延`。

实测网易云服务端对这四个尺寸都**完整保留**了我们的结构：

```
原图          帧=120 画布=240,240 alpha=0 部分帧=0 体积=1428300B
param=180y180 帧=120 画布=180,180 alpha=0 部分帧=0 体积=878040B
param=140y140 帧=120 画布=140,140 alpha=0 部分帧=0 体积=616846B
param=60y60   帧=120 画布=60,60   alpha=0 部分帧=0 体积=176310B
```

即：缩放器本身没问题，之前的小图抽搐 100% 来自上传文件里的部分更新帧。

## 症状 A：抽帧过度（最早踩的坑）

源图 120 帧 × 50ms = 20fps。为了「体积稳」按老经验抽到 24 帧 →
每帧 250ms = **4fps**，动作一格一格蹦。

| 变体 | fps | 帧间差均值 |
|---|---|---|
| 24 帧 | 4 | 2.80/255 |
| 60 帧 | 10 | 2.09/255 |
| 120 帧 | 20 | 1.63/255 |

结论：**不要抽帧**。240px × 120 帧才 1~1.5 MB，5 MB 限制完全够用。
老文档里「10~27 帧最稳」是在默认编码（部分更新帧）下的经验，
而部分更新帧本身才是小图抽搐的根源——两个问题叠在一起，容易互相掩盖。

## 提速（例如 1.5×）的正确做法

不要抽帧。直接缩放 ANMF 里的帧时延字段：

- 累计取整，避免逐帧四舍五入累积误差：
  `dur_i = round(cum_i) - round(cum_{i-1})`，`cum_i = (原累计时长) / speed`
- 1.5× → 50ms 变 33/34ms 交替，总时长 4000ms（精确 1.500×）
- 只改每帧 3 字节，不重新编码，画面像素零损失
- **GIF 只有 10ms 精度**，1.5× 要用 30/40ms 交替才凑得出 4000ms

```bash
python scripts/make_animated_webp.py in.gif out.webp --speed 1.5
```

## 环境坑：Windows 上 git / curl 可能整条链都不通

本机实测：

| 工具 | 结果 |
|---|---|
| `git clone/ls-remote` | `schannel: AcquireCredentialsHandle failed: SEC_E_NO_CREDENTIALS`，或直接 connect 超时 |
| `curl`（Windows 自带） | 同样的 schannel 报错 |
| `python urllib` | 正常 |
| `gh` CLI | 正常 |

不是网络问题（socket 直连 443 只要 0.1s），是 schannel 在受限会话里拿不到凭证。
拉仓库/下载用 python 或 `gh api`；`GIT_SSL_BACKEND=openssl` 不一定救得回来。

## 另一个坑：`window.WM` 是异步注入的

`core.js` 里通过 `initWatchman(...)` 注入 `window.WM`，不是页面一加载就有。
粘脚本立刻取 `checkToken` 会拿到空字符串。做法：轮询等最多几秒。

```js
let checkToken = '';
for (let i = 0; i < 30 && !checkToken; i++) {
  checkToken = await getToken(RISK_KEY);
  if (!checkToken) await new Promise((r) => setTimeout(r, 200));
}
```

风控 key 本身实测稳定：`bd5d2f973ef74cd2a61325a412ae54d9`（在 `core_*.js` 里
`WM.getToken("...")` 可直接 grep 到，比 grep `pt_profile_update.js` 更靠谱）。