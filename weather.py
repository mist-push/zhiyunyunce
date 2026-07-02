"""和风天气 API 集成模块 - 获取实时天气数据"""

import requests
from datetime import datetime

# 和风天气 API 配置
QWEATHER_KEY = '3d6ad2a669664c2895bacce257e1058b'
QWEATHER_HOST = 'https://mh78m3jcex.re.qweatherapi.com'
WEATHER_NOW_API = f'{QWEATHER_HOST}/v7/weather/now'
WEATHER_3D_API = f'{QWEATHER_HOST}/v7/weather/3d'

# 内置常用城市 Location ID 映射（避免 geoapi 不可用时无法查询）
CITY_IDS = {
    '北京': '101010100', '天津': '101030100', '石家庄': '101090101',
    '保定': '101090201', '唐县': '101090201', '涿州': '101090206',
    '唐山': '101090501', '秦皇岛': '101091101', '邯郸': '101090401',
    '太原': '101100101', '呼和浩特': '101080101',
    '沈阳': '101070101', '大连': '101070201', '鞍山': '101070301',
    '长春': '101060101', '吉林': '101060201', '延吉': '101060301',
    '哈尔滨': '101050101', '齐齐哈尔': '101050201', '牡丹江': '101050301',
    '佳木斯': '101050401', '大庆': '101050901',
    '上海': '101020100', '南京': '101190101', '苏州': '101190401',
    '无锡': '101190501', '杭州': '101210101', '宁波': '101210401',
    '温州': '101210701', '合肥': '101220101', '福州': '101230101',
    '厦门': '101230201', '济南': '101120101', '青岛': '101120201',
    '烟台': '101120501', '潍坊': '101120601', '郑州': '101180101',
    '开封': '101180201', '洛阳': '101180301', '南昌': '101240101',
    '广州': '101280101', '深圳': '101280601', '东莞': '101281601',
    '佛山': '101280801', '南宁': '101300101', '海口': '101310101',
    '香港': '101320101', '澳门': '101330101',
    '成都': '101270101', '重庆': '101040100', '贵阳': '101260101',
    '昆明': '101290101', '拉萨': '101140101',
    '西安': '101110101', '兰州': '101160101', '西宁': '101150101',
    '银川': '101170101', '乌鲁木齐': '101130101',
    '武汉': '101200101', '长沙': '101250101', '湘潭': '101250301',
    '台北': '101340101',
}


def _find_city_id(location_name):
    """从内置映射中查找城市 ID，支持模糊匹配"""
    if not location_name:
        return None
    # 精确匹配
    if location_name in CITY_IDS:
        return CITY_IDS[location_name]
    # 模糊匹配（如"保定市唐县"包含"保定"）
    for name, cid in CITY_IDS.items():
        if name in location_name or location_name in name:
            return cid
    return None


def get_weather(location_name):
    """
    获取指定地点的实时天气数据

    和风天气免费版需要在控制台绑定服务器IP才能使用，
    若 API 调用失败会自动返回 None（由调用方降级为模拟数据）。

    Args:
        location_name: 地点名称，如"保定"、"唐县"、"北京市"

    Returns:
        dict 或 None:
        {
            'temperature': 28,       # 当前温度(°C)
            'humidity': 60,           # 相对湿度(%)
            'rainfall': 0.0,          # 当日累计降水量(mm)
            'text': '晴',             # 天气现象描述
            'wind_dir': '南风',       # 风向
            'wind_speed': 15,         # 风速(km/h)
            'obs_time': '...',        # 观测时间
            'source': 'qweather'      # 数据来源标识
        }
    """
    if not location_name:
        return None

    # 确定查询参数（优先用内置 City ID，否则用地点名称）
    loc_id = _find_city_id(location_name)
    location_param = loc_id if loc_id else location_name

    result = {
        'source': 'qweather',
        'obs_time': datetime.now().strftime('%Y-%m-%dT%H:%M+08:00')
    }

    # 1. 获取实时天气
    try:
        resp = requests.get(WEATHER_NOW_API, params={
            'location': location_param,
            'key': QWEATHER_KEY
        }, timeout=5)
        data = resp.json()
        if data.get('code') == '200':
            now = data['now']
            result['temperature'] = float(now['temp'])
            result['humidity'] = int(now['humidity'])
            result['text'] = now['text']
            result['wind_dir'] = now['windDir']
            result['wind_speed'] = float(now['windSpeed'])
            result['obs_time'] = data.get('updateTime', result['obs_time'])
        else:
            print(f'[天气API] 实时天气返回异常: {data.get("code")}')
            return None
    except Exception as e:
        print(f'[天气API] 获取实时天气失败: {e}')
        return None

    # 2. 获取当天降雨量
    try:
        resp = requests.get(WEATHER_3D_API, params={
            'location': location_param,
            'key': QWEATHER_KEY
        }, timeout=5)
        data = resp.json()
        if data.get('code') == '200' and data.get('daily'):
            result['rainfall'] = float(data['daily'][0].get('precip', 0))
        else:
            result['rainfall'] = 0.0
    except Exception:
        result['rainfall'] = 0.0

    return result


def format_location_for_api(plot_location):
    """
    将地块位置格式化为适合 API 查询的地址

    地块位置可能是"保定市唐县"、"唐县"、"保定市唐县（第3号地块）"等格式。
    """
    if not plot_location:
        return None
    # 去除括号内的附属信息
    loc = plot_location.split('(')[0].split('（')[0].strip()
    return loc if loc else None
