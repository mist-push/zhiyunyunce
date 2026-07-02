"""配置管理器 - 读写 JSON 配置文件，持久化系统设置"""
import os
import json

CONFIG_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'system_config.json')

DEFAULT_CONFIG = {
    # 模型参数
    'model': {
        'confidence_threshold': 0.30,
        'iou_threshold': 0.45,
        'batch_size': 4,
        'max_image_size': 640,
        'max_file_size': 10,
    },
    # 系统参数
    'system': {
        'register_mode': 'open',
        'session_timeout': 3600,
        'backup_interval': 24,
        'log_retention': 30,
    },
    # 预警配置
    'alert': {
        'low_confidence': 0.30,      # 低于此值不触发预警
        'high_confidence': 0.80,      # 高于此值自动确认复核
        'auto_review': True,          # 高置信度自动通过复核
        'alert_notification': True,   # 是否生成预警
    }
}


def load_config():
    """加载配置，如果文件不存在则返回默认配置"""
    if not os.path.exists(CONFIG_PATH):
        return dict(DEFAULT_CONFIG)
    try:
        with open(CONFIG_PATH, 'r', encoding='utf-8') as f:
            data = json.load(f)
        # 确保所有默认字段都存在
        merged = dict(DEFAULT_CONFIG)
        for section in merged:
            if section in data:
                merged[section].update(data[section])
        return merged
    except (json.JSONDecodeError, IOError):
        return dict(DEFAULT_CONFIG)


def save_config(config):
    """保存配置到 JSON 文件"""
    os.makedirs(os.path.dirname(CONFIG_PATH), exist_ok=True)
    with open(CONFIG_PATH, 'w', encoding='utf-8') as f:
        json.dump(config, f, ensure_ascii=False, indent=2)


def get_config(section=None, key=None):
    """获取配置项"""
    config = load_config()
    if section is None:
        return config
    if key is None:
        return config.get(section, {})
    return config.get(section, {}).get(key)


def update_config(section, key, value):
    """更新单个配置项"""
    config = load_config()
    if section not in config:
        config[section] = {}
    config[section][key] = value
    save_config(config)


def update_section(section, data):
    """更新整个配置节"""
    config = load_config()
    if section not in config:
        config[section] = {}
    config[section].update(data)
    save_config(config)
