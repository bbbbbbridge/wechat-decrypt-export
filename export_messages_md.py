"""
从解密数据库提取微信消息，输出为 Obsidian 友好的 Markdown 格式。
处理文字消息 + 语音转文字转录。
"""
import sqlite3
import hashlib
import re
import os
import json
import zstandard as zstd
from datetime import datetime

# ===== 配置（根据实际情况修改） =====
_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))

# 解密后的数据库路径（修改为实际路径）
MSG_DB = os.path.join(_SCRIPT_DIR, 'decrypted', 'message', 'message_0.db')
CONTACT_DB = os.path.join(_SCRIPT_DIR, 'decrypted', 'contact', 'contact.db')

# 语音转录文件（如果已有 Whisper 转录结果），设为 None 则跳过
TRANSCRIBE_FILE = None  # 例如: r'voice_transcribe.txt'

# 输出文件
OUTPUT_MD = '聊天记录_导出.md'
OUTPUT_VOICE_MD = '语音转录_校准版.md'

# 目标联系人的 wxid（从 contact.db 的 Name2Id 表查找或运行一次脚本自动列出）
TARGET_USERNAME = 'wxid_xxxxxxxx'  # 修改为实际 wxid
TARGET_DISPLAY = '联系人显示名'     # 修改为实际显示名

# 自己的微信 wxid
MY_USERNAME = 'wxid_yyyyyyyy'      # 修改为自己的 wxid
MY_DISPLAY = '我'

# ===== 消息类型映射 =====
MSG_TYPE_MAP = {
    1: '文本', 3: '图片', 34: '语音', 42: '名片',
    43: '视频', 47: '表情', 48: '位置', 49: '链接/文件',
    50: '通话', 10000: '系统', 10002: '撤回',
}

zstd_dctx = zstd.ZstdDecompressor()

def decompress_content(content, ct):
    """解压 zstd 压缩的消息内容"""
    if ct == 4 and isinstance(content, bytes):
        try:
            return zstd_dctx.decompress(content).decode('utf-8', errors='replace')
        except Exception:
            return None
    if isinstance(content, bytes):
        try:
            return content.decode('utf-8', errors='replace')
        except Exception:
            return None
    return content


def split_msg_type(t):
    """拆分 WeChat 复合消息类型"""
    try:
        t = int(t)
    except (TypeError, ValueError):
        return 0, 0
    if t > 0xFFFFFFFF:
        return t & 0xFFFFFFFF, t >> 32
    return t, 0


def format_msg(base_type):
    """获取消息类型的文字描述"""
    return MSG_TYPE_MAP.get(base_type, f'未知类型({base_type})')


def load_transcriptions():
    """加载已有的语音转文字转录，返回 {datetime_str: text} 映射"""
    transcriptions = {}
    if not os.path.exists(TRANSCRIBE_FILE):
        print(f'[WARN] 转录文件不存在: {TRANSCRIBE_FILE}')
        return transcriptions

    with open(TRANSCRIBE_FILE, 'r', encoding='utf-8') as f:
        lines = f.readlines()

    current_time = None
    for line in lines:
        line = line.strip()
        if not line:
            continue
        # 匹配时间戳: [2025-08-04 11:41:15]
        time_match = re.match(r'^\[(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})\]', line)
        if time_match:
            current_time = time_match.group(1)
            text = line[time_match.end():].strip()
            if text and current_time:
                transcriptions[current_time] = text
                # Also store with seconds rounded
                dt = datetime.strptime(current_time, '%Y-%m-%d %H:%M:%S')
                key_alt = dt.strftime('%Y-%m-%d %H:%M:%S')
                transcriptions[key_alt] = text

    print(f'加载了 {len(transcriptions)} 条语音转录')
    return transcriptions


def extract_messages(transcriptions):
    """从数据库提取消息"""
    conn = sqlite3.connect(MSG_DB)

    # 计算 Dimak 的表名
    table_hash = hashlib.md5(TARGET_USERNAME.encode()).hexdigest()
    table_name = f'Msg_{table_hash}'

    # 检查表是否存在
    tables = [t[0] for t in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()]
    if table_name not in tables:
        print(f'[ERROR] 消息表 {table_name} 不存在')
        conn.close()
        return []

    # 获取 Name2Id 映射（注意：WeChat 4.0 中 real_sender_id 不一定等于 Name2Id rowid）
    id_to_username = {}
    try:
        for r in conn.execute("SELECT rowid, user_name FROM Name2Id").fetchall():
            id_to_username[r[0]] = r[1]
    except Exception:
        pass

    # 通过分析表中的 sender_id 分布来确定正确映射
    # 在 1-on-1 聊天中，sender_id 值直接标识发送者
    # 但需要交叉验证：哪个 sender_id 对应 Dimak，哪个对应桥仔
    sender_counts = dict(conn.execute(
        f"SELECT real_sender_id, COUNT(*) FROM [{table_name}] GROUP BY real_sender_id"
    ).fetchall())
    sender_ids = list(sender_counts.keys())
    print(f'发现发送者 ID: {sender_ids} (消息数: {sender_counts})')

    # 构建 sender_id → display name 映射
    # 策略：通过 Name2Id 查找 wxid，再用 contact DB 的昵称区分
    sender_map = {}
    for sid in sender_ids:
        username = id_to_username.get(sid, '')
        if username == MY_USERNAME:
            sender_map[sid] = MY_DISPLAY
        elif username == TARGET_USERNAME:
            sender_map[sid] = TARGET_DISPLAY
        else:
            # Name2Id 映射不了的，用接触DB的昵称
            sender_map[sid] = f'未知({sid})'

    # 如果映射结果看起来反了（Name2Id 可能不可靠），用消息数判断
    # Dimak 通常是说话更多的人（536 vs 223）
    mapped_values = list(sender_map.values())
    if MY_DISPLAY in mapped_values and TARGET_DISPLAY in mapped_values:
        my_sid = [k for k, v in sender_map.items() if v == MY_DISPLAY][0]
        target_sid = [k for k, v in sender_map.items() if v == TARGET_DISPLAY][0]
        # 如果"我"的消息多于对方，说明映射反了（Name2Id rowid ≠ real_sender_id）
        if sender_counts.get(my_sid, 0) > sender_counts.get(target_sid, 0):
            print(f'[INFO] 检测到 Name2Id 映射可能反转，自动纠正...')
            sender_map[my_sid] = TARGET_DISPLAY
            sender_map[target_sid] = MY_DISPLAY

    print(f'发送者映射: {sender_map}')

    # 查询消息
    rows = conn.execute(f"""
        SELECT local_id, local_type, create_time, real_sender_id,
               message_content, WCDB_CT_message_content
        FROM [{table_name}]
        ORDER BY create_time ASC
    """).fetchall()

    print(f'从 {table_name} 提取了 {len(rows)} 条消息')

    messages = []
    for local_id, local_type, create_time, real_sender_id, content, ct in rows:
        # 解压
        text = decompress_content(content, ct)

        # 解析消息类型
        base_type, sub_type = split_msg_type(local_type)

        # 确定发送者
        sender = sender_map.get(real_sender_id, f'未知({real_sender_id})')

        # 格式化时间
        dt = datetime.fromtimestamp(create_time)
        time_str = dt.strftime('%Y-%m-%d %H:%M:%S')
        date_str = dt.strftime('%Y-%m-%d')

        # 格式化消息
        msg = {
            'local_id': local_id,
            'time': time_str,
            'date': date_str,
            'sender': sender,
            'base_type': base_type,
            'raw_text': text,
            'display_text': '',
            'is_voice': False,
        }

        if base_type == 1:
            # 文本消息
            msg['display_text'] = text or ''
        elif base_type == 34:
            # 语音消息 - 尝试匹配转录
            msg['is_voice'] = True
            transcription = find_transcription(time_str, transcriptions)
            if transcription:
                msg['display_text'] = f'🎤 {transcription}'
            else:
                msg['display_text'] = '🎤 [语音]'
        elif base_type == 3:
            msg['display_text'] = '📷 [图片]'
        elif base_type == 47:
            msg['display_text'] = '😊 [表情]'
        elif base_type == 43:
            msg['display_text'] = '🎬 [视频]'
        elif base_type == 50:
            msg['display_text'] = '📞 [通话]'
        elif base_type == 49:
            msg['display_text'] = f'📎 [链接/文件]' + (f' {text[:80]}...' if text else '')
        elif base_type == 10000:
            msg['display_text'] = f'🔔 [系统消息] {text or ""}'
        elif base_type == 10002:
            msg['display_text'] = '↩️ [已撤回]'
        else:
            type_label = format_msg(base_type)
            msg['display_text'] = f'[{type_label}] {text or ""}'

        messages.append(msg)

    conn.close()
    return messages


def find_transcription(msg_time, transcriptions):
    """为语音消息查找匹配的转录文本"""
    if not transcriptions:
        return None

    # 精确匹配
    if msg_time in transcriptions:
        return transcriptions[msg_time]

    # 模糊匹配（时间可能差几秒）
    try:
        dt = datetime.strptime(msg_time, '%Y-%m-%d %H:%M:%S')
        for delta in range(-5, 6):
            alt = datetime.fromtimestamp(dt.timestamp() + delta).strftime('%Y-%m-%d %H:%M:%S')
            if alt in transcriptions:
                return transcriptions[alt]
    except Exception:
        pass

    return None


def write_markdown(messages, output_path):
    """将消息写为 Markdown 格式"""
    with open(output_path, 'w', encoding='utf-8') as f:
        f.write(f'# 微信聊天记录\n\n')
        f.write(f'**联系人**: {TARGET_DISPLAY} (Dimak)\n\n')
        f.write(f'**消息总数**: {len(messages)}\n\n')
        f.write(f'**导出时间**: {datetime.now().strftime("%Y-%m-%d %H:%M:%S")}\n\n')
        f.write(f'---\n\n')

        current_date = ''
        for msg in messages:
            # 日期分段
            if msg['date'] != current_date:
                current_date = msg['date']
                f.write(f'## {current_date}\n\n')

            # 语音消息特殊格式
            if msg['is_voice'] and msg['display_text'] != '🎤 [语音]':
                f.write(f'**[{msg["time"]}] {msg["sender"]}**: {msg["display_text"]}\n\n')
            else:
                f.write(f'**[{msg["time"]}] {msg["sender"]}**: {msg["display_text"]}\n\n')

    print(f'Markdown 已写入: {output_path}')


def write_voice_calibration_md(messages, output_path):
    """输出语音转录校准文件（需要手动/AI 校对）"""
    voice_msgs = [m for m in messages if m['is_voice']]

    with open(output_path, 'w', encoding='utf-8') as f:
        f.write(f'# 语音转录校准\n\n')
        f.write(f'**联系人**: {TARGET_DISPLAY}\n\n')
        f.write(f'**语音消息数**: {len(voice_msgs)}\n\n')
        f.write(f'> ⚠️ 以下转录由 Whisper tiny 模型生成，存在繁体和错别字，需要校准。\n')
        f.write(f'> 请逐条修正后替换原始文本。\n\n')
        f.write(f'---\n\n')

        current_date = ''
        for msg in messages:
            if not msg['is_voice']:
                continue

            if msg['date'] != current_date:
                current_date = msg['date']
                f.write(f'## {current_date}\n\n')

            display = msg['display_text'].replace('🎤 ', '')
            f.write(f'- [ ] **[{msg["time"]}] {msg["sender"]}**\n')
            f.write(f'  - 原文: {display}\n')
            f.write(f'  - 修正: _\n')
            f.write(f'\n')

    print(f'校准文件已写入: {output_path}')


def main():
    print('=' * 60)
    print('  微信消息 → Markdown 导出')
    print('=' * 60)

    # 1. 加载转录
    transcriptions = load_transcriptions()

    # 2. 提取消息
    messages = extract_messages(transcriptions)

    if not messages:
        print('[ERROR] 没有提取到消息')
        return

    # 统计
    voice_count = sum(1 for m in messages if m['is_voice'])
    text_count = sum(1 for m in messages if m['base_type'] == 1)
    other_count = len(messages) - voice_count - text_count

    print(f'\n消息统计:')
    print(f'  总计: {len(messages)} 条')
    print(f'  文字: {text_count} 条')
    print(f'  语音: {voice_count} 条')
    print(f'  其他: {other_count} 条')

    # 3. 写入 Markdown
    write_markdown(messages, OUTPUT_MD)

    # 4. 写入校准文件
    write_voice_calibration_md(messages, OUTPUT_VOICE_MD)

    print(f'\n完成! 输出文件:')
    print(f'  聊天记录: {OUTPUT_MD}')
    print(f'  语音校准: {OUTPUT_VOICE_MD}')


if __name__ == '__main__':
    main()
