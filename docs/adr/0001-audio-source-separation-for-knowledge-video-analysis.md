# ADR-0001：知识类视频暂不接入音源分离

- **状态**：Deferred（暂缓）
- **日期**：2026-12-11
- **决策人**：项目维护者
- **范围**：videolab 的知识类视频观看、转录与分析流程

## 背景

生产环境中曾出现背景音乐（BGM）干扰转录的情况。开启 VAD 后误识别有所缓解，但 VAD 只能判断语音可能出现的时间段，不能从混音中恢复对白，也不能保留或区分音乐、音效和环境声。

本次调研的目标是了解主流开源音源分离方案，为以后需要时选型。`D:/workspace/Video/rea-video` 仅作为外部参考仓库，不属于本项目维护范围，也不作为本决策的实现目标。

## 调研结论

### 1. 音乐分轨模型

- **Demucs / HTDemucs**：成熟的通用音乐分轨方案，常见输出为 vocals、drums、bass、other。它适合歌曲和音乐制作场景，但训练目标不是“对白 / 配乐 / 音效”三分离。
- **UVR 生态**：Ultimate Vocal Remover 及 `python-audio-separator` 提供统一的模型和推理入口，覆盖 MDX-Net、VR Arch、MDX23C、Demucs、RoFormer 等。UVR 是工具和模型生态，不能简单视为一个模型。
- **BS-RoFormer / Mel-Band RoFormer**：在歌声与伴奏分离上很有竞争力，适合 BGM 含明显歌声的情况；口语对白不是它的主要目标。
- **Spleeter / Open-Unmix**：适合快速基线和低资源部署，当前不应默认视为质量首选。

### 2. 影视对白、音乐、音效分离

- **BandIt / DnR 系列**：直接面向 cinematic audio source separation，目标是 dialogue、music、effects，和视频转录预处理的需求最接近。
- **TIGER-DnR**：针对影视混音的三分离模型；官方代码和预训练模型已公开。
- **DBS-TIGER-DnR**：在 TIGER 基础上使用动态频带划分，模型卡给出 44.1 kHz 单声道、约 1M 参数，以及 DnR v2 测试集的 speech SI-SDR 15.90 dB、music 7.78 dB、SFX 6.70 dB。它是未来重新评估时的首选候选之一。
- **MRX**：同样面向 DnR/影视三分离，可作为轻量模型对照。

### 3. 通用提示式分离和语音增强

- **AudioSep**：可以用自然语言描述目标声音，适合探索开放域的目标音提取。
- **SAM-Audio**：支持文字、视频视觉提示和时间区间提示，代表更前沿的通用音频分离方向；官方仓库要求申请模型 checkpoint，推荐 CUDA，接入成本和运行成本都较高。
- **MossFormer2 / ClearerVoice**：重点是语音增强和语音分离，适合只追求 ASR 可懂度的场景；它们不等价于能保留完整音效的影视三分离。
- **TUSS**：用任务提示统一处理多种分离任务，研究价值高，但更像研究基线而不是当前项目的轻量依赖。

## 决策

当前不把音源分离接入 videolab 的默认知识类视频流程。继续使用现有的字幕优先、必要时转录、VAD 辅助的流程，避免为大多数知识视频引入额外模型下载、推理时间、显存/内存占用和音频伪影。

这不是否定音源分离的技术价值，而是把它作为按需能力保留。以后出现持续的 BGM 干扰，或需要对白、配乐、音效分别分析时，再基于实测数据引入。

## 取舍与风险

### 保留当前方案的收益

- 默认流程更简单，首次运行不需要下载大型分离模型。
- 不会因为分离伪影、声码器失真或错误抑制而损害原始音频。
- 对没有明显 BGM 的知识类视频，不为有限收益付出固定成本。

### 延后接入的代价

- 在强 BGM、音乐和对白频段重叠的素材上，VAD 不能完全阻止 ASR 误识别。
- 当前不能同时可靠地产出对白、音乐、音效三条可独立审听的轨道。

## 未来重新评估条件

满足任一条件时重新评估：

1. 收集到一组有代表性的知识视频样本，确认 BGM 导致的转录错误是重复出现的问题。
2. 需要输出音频分析结果，例如音乐段、音效段、对白段或声音来源时间线。
3. 需要对同一视频执行对白转录、音乐识别和音效检测，并希望减少各任务之间的互相干扰。

重新评估时至少比较以下路径：

```text
原始混音 → VAD → ASR
原始混音 → DBS-TIGER-DnR / TIGER-DnR → ASR
原始混音 → BandIt / DnR → ASR
原始混音 → 语音增强模型 → ASR
```

评估指标包括：CER/WER、纯音乐区间的误识别率、对白可懂度、处理时长、峰值内存/显存、输出与原始混音的时间对齐，以及人工听感。若没有带真值字幕或干净对白的样本，不应只凭听感宣布某个模型“更强”。

## 参考资料

- Demucs：<https://github.com/facebookresearch/demucs>
- `python-audio-separator`：<https://github.com/nomadkaraoke/python-audio-separator>
- BS-RoFormer：<https://arxiv.org/abs/2309.02612>
- Mel-Band RoFormer：<https://arxiv.org/abs/2310.01809>
- TIGER：<https://github.com/JusperLee/TIGER>
- DBS-TIGER-DnR：<https://huggingface.co/JusperLee/DBS-TIGER-DnR>
- Dynamic Band Splitting：<https://github.com/JusperLee/Dynamic-Band-Splitting>
- AudioSep：<https://github.com/Audio-AGI/AudioSep>
- SAM-Audio：<https://github.com/facebookresearch/sam-audio>
- ClearerVoice / MossFormer2：<https://github.com/modelscope/ClearerVoice-Studio>
- TUSS：<https://github.com/merlresearch/unified-source-separation>

