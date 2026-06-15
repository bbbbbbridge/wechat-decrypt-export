"""
语音转录校准工具 — 批量修正 Whisper 转录中的错别字和繁简体问题。

用法：
  1. 将修正映射填入下方的 CORRECTIONS 字典
  2. 运行: python calibrate_voice.py
  3. 脚本会同时更新校准文件和聊天记录 MD 文件

Whisper 常见错误类型：
  - 繁体→简体: 幫→帮, 從→从, 開→开, 麼→么, 對→对
  - 同音错别字: 班→搬, 汤→趟, 似→死, 板→般
  - 断句缺失: 补标点和空格
  - 随机外语/乱码: 标记或删除
"""
import re
import os
import io
import sys

# ===== 文件路径配置 =====
CHAT_MD = '聊天记录_导出.md'           # 主聊天记录 Markdown 文件
VOICE_CALIBRATION_MD = '语音转录_校准版.md'  # 语音校准文件

# ===== 原文 → 修正后 的映射 =====
# 格式: "Whisper 识别错误的原文": "修正后的正确文本",
CORRECTIONS = {
    # === 示例（请替换为自己的内容） ===
    # "我今天幫我另外一個女同事幫了一張桌子":
    #     "我今天帮我另外一个女同事搬了一张桌子",
    # "他们是被意的知道是活但是就不想干":
    #     "他们是故意的，知道是活但是就不想干",
}


def apply_corrections(calibration_file, output_file=None):
    """将修正应用到校准文件"""
    if output_file is None:
        output_file = calibration_file

    if not os.path.exists(calibration_file):
        print(f'[WARN] 校准文件不存在: {calibration_file}')
        return 0

    with open(calibration_file, 'r', encoding='utf-8') as f:
        content = f.read()

    corrected_count = 0
    for original, corrected in CORRECTIONS.items():
        old_block = f'  - 原文: {original}\n  - 修正: _'
        new_block = f'  - 原文: {original}\n  - 修正: {corrected}'
        if old_block in content:
            content = content.replace(old_block, new_block, 1)
            corrected_count += 1

    with open(output_file, 'w', encoding='utf-8') as f:
        f.write(content)

    print(f'校准文件修正了 {corrected_count}/{len(CORRECTIONS)} 条')
    return corrected_count


def apply_to_chat_md(chat_file, output_file=None):
    """将修正应用到聊天记录 MD"""
    if output_file is None:
        output_file = chat_file

    if not os.path.exists(chat_file):
        print(f'[WARN] 聊天文件不存在: {chat_file}')
        return 0

    with open(chat_file, 'r', encoding='utf-8') as f:
        content = f.read()

    corrected_count = 0
    for original, corrected in CORRECTIONS.items():
        voice_pattern = f'🎤 {original}'
        voice_replacement = f'🎤 {corrected}'
        if voice_pattern in content:
            content = content.replace(voice_pattern, voice_replacement, 1)
            corrected_count += 1

    with open(output_file, 'w', encoding='utf-8') as f:
        f.write(content)

    print(f'聊天记录中修正了 {corrected_count} 条语音转录')
    return corrected_count


if __name__ == '__main__':
    # 确保控制台输出 UTF-8
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')

    script_dir = os.path.dirname(os.path.abspath(__file__))
    chat_path = os.path.join(script_dir, CHAT_MD)
    voice_path = os.path.join(script_dir, VOICE_CALIBRATION_MD)

    print('=== 应用语音转录修正 ===')
    print(f'修正条目数: {len(CORRECTIONS)}')

    if not CORRECTIONS:
        print('CORRECTIONS 字典为空，请先填入修正映射后再运行。')
        print('格式示例:')
        print('  CORRECTIONS = {')
        print('      "错误原文": "修正文本",')
        print('      ...')
        print('  }')
        sys.exit(0)

    apply_corrections(voice_path)
    apply_to_chat_md(chat_path)
    print('\n完成!')
