"""智耘云策 - 面向县域农业的AI病虫害识别与种植决策平台"""
import os
import random
import uuid
from datetime import datetime, timedelta
from io import BytesIO

from flask import (Flask, render_template, request, redirect, url_for,
                   flash, jsonify, session, send_from_directory, send_file)
from flask_login import (LoginManager, login_user, logout_user,
                         login_required, current_user)
from werkzeug.utils import secure_filename
from PIL import Image

from models import db, User, Plot, RecognitionRecord, FarmRecord, Alert, beijing_now
from knowledge_base import (PEST_KNOWLEDGE_BASE, CROP_GROWTH_ADVICE,
                             get_pest_by_name, get_growth_advice,
                             get_weather_alert, search_pest)
from detector import detect_pest  # 导入真正的AI识别模块
from pdf_generator import generate_recognize_report  # PDF报告生成
from weather import get_weather, format_location_for_api  # 和风天气API
from deepseek_client import chat_with_deepseek  # DeepSeek AI助手
from config_manager import get_config, update_section, load_config

app = Flask(__name__)

# ===== 配置 =====
app.config['SECRET_KEY'] = os.environ.get('SECRET_KEY', 'zhiyunyunce-secret-key-2026')
app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///zhiyunyunce.db'
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
app.config['UPLOAD_FOLDER'] = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'static', 'uploads')
app.config['MAX_CONTENT_LENGTH'] = 16 * 1024 * 1024  # 16MB
ALLOWED_EXTENSIONS = {'png', 'jpg', 'jpeg', 'gif', 'bmp'}
CROP_TYPES = ['小麦', '水稻', '玉米', '番茄', '黄瓜', '棉花', '苹果', '甜椒',
              '蓝莓', '樱桃', '桃', '马铃薯', '覆盆子', '大豆', '南瓜', '草莓', '葡萄',
              '果树', '蔬菜']
GROWTH_STAGES = ['播种期', '育苗期', '苗期', '分蘖期', '拔节期', '抽穗期',
                 '开花期', '结果期', '灌浆期', '成熟期', '采收期', '其他']

os.makedirs(app.config['UPLOAD_FOLDER'], exist_ok=True)

# ===== 初始化扩展 =====
db.init_app(app)
login_manager = LoginManager()
login_manager.init_app(app)
login_manager.login_view = 'login'
login_manager.login_message = '请先登录后再访问此页面。'


@login_manager.user_loader
def load_user(user_id):
    return User.query.get(int(user_id))


def allowed_file(filename):
    return '.' in filename and filename.rsplit('.', 1)[1].lower() in ALLOWED_EXTENSIONS


def validate_image(filepath):
    """使用PIL验证文件是否为真实的图片（检查文件头，而非仅后缀名）"""
    try:
        img = Image.open(filepath)
        img.verify()  # 验证文件头是否为有效图片格式
        return True
    except Exception:
        return False


def assess_spread_risk(pest_name, current_record, user_id):
    """评估病虫害扩散风险 - 基于历史识别记录分析扩散趋势和复查要求"""
    if not pest_name or '健康' in pest_name:
        return {'level': 'none', 'level_label': '无需评估', 'has_risk': False,
                'factors': [], 're_inspection': '', 'same_plot_count': 0,
                'other_plot_count': 0, 'recent_count': 0}

    same_pest_records = (RecognitionRecord.query
                         .filter(RecognitionRecord.user_id == user_id,
                                 RecognitionRecord.pest_name == pest_name,
                                 RecognitionRecord.id != current_record.id)
                         .order_by(RecognitionRecord.created_at.desc())
                         .all())
    now = beijing_now()

    same_plot_records = [r for r in same_pest_records if r.plot_id == current_record.plot_id]
    other_plot_records = [r for r in same_pest_records if r.plot_id != current_record.plot_id]
    affected_other_plot_ids = set(r.plot_id for r in other_plot_records)

    risk_score = 0
    risk_factors = []

    # 1. 同地块反复检出 → 持续感染风险
    total_on_plot = len(same_plot_records) + 1  # + 当前记录
    if total_on_plot >= 3:
        risk_score += 3
        risk_factors.append(f"该地块已累计检出 {total_on_plot} 次同种病虫害，存在持续感染风险")
    elif total_on_plot >= 2:
        risk_score += 1
        risk_factors.append(f"该地块此前曾检出同种病虫害（累计 {total_on_plot} 次），需关注是否复发")

    # 2. 跨地块扩散 → 蔓延风险
    if len(affected_other_plot_ids) >= 2:
        risk_score += 3
        risk_factors.append(f"已有 {len(affected_other_plot_ids)} 个其他地块出现同种病虫害，扩散风险较高")
    elif len(affected_other_plot_ids) >= 1:
        risk_score += 2
        risk_factors.append(f"已有 {len(affected_other_plot_ids)} 个其他地块出现同种病虫害，需警惕扩散")

    # 3. 近期频繁检出（7天内）→ 活跃爆发风险
    recent_records = [r for r in same_pest_records if (now - r.created_at).days <= 7]
    recent_total = len(recent_records) + 1  # + 当前记录
    if recent_total >= 3:
        risk_score += 3
        risk_factors.append(f"近7天内频繁检出（{recent_total} 次），病虫害处于活跃爆发期")
    elif recent_total >= 2:
        risk_score += 1
        risk_factors.append(f"近7天内检出 {recent_total} 次同种病虫害，发生较频繁")

    # 4. 同地块上次检出距今时间短 → 防治效果不佳
    if same_plot_records:
        last_same = same_plot_records[0]
        days_since = (now - last_same.created_at).days
        if days_since <= 7:
            risk_score += 2
            risk_factors.append(f"上次同地块检出仅隔 {days_since} 天，防治效果可能不理想")
        elif days_since <= 14:
            risk_score += 1
            risk_factors.append(f"上次同地块检出现在已过 {days_since} 天，建议继续监测")

    # 确定风险等级
    if risk_score >= 6:
        level = 'high'
        level_label = '高风险'
        badge_class = 'bg-danger'
        re_inspection = ('【强烈建议】立即对同地块及周边地块进行全面复查，加密监测频率至每2-3天一次。'
                         '建议扩大施药范围，对周边健康地块进行预防性处理，防止病虫害大面积扩散蔓延。')
    elif risk_score >= 3:
        level = 'medium'
        level_label = '中风险'
        badge_class = 'bg-warning text-dark'
        re_inspection = ('【建议复查】请在3-5天内对该地块进行复查，同时关注周边地块是否有类似症状出现。'
                         '如发现扩散迹象，及时扩大防治范围。')
    elif risk_score >= 1:
        level = 'low'
        level_label = '低风险'
        badge_class = 'bg-info'
        re_inspection = ('【常规监测】按标准复查计划执行即可。'
                         '注意日常巡田观察，发现异常及时上报。')
    else:
        level = 'none'
        level_label = '无风险'
        badge_class = 'bg-success'
        re_inspection = '首次发现，按标准防治方案处理即可。'

    return {
        'level': level,
        'level_label': level_label,
        'badge_class': badge_class,
        'risk_score': risk_score,
        'factors': risk_factors,
        're_inspection': re_inspection,
        'same_plot_total': total_on_plot,
        'other_plot_count': len(affected_other_plot_ids),
        'recent_total': recent_total,
        'has_risk': risk_score > 0
    }


def generate_planting_decision(plot, user_id):
    """种植决策引擎 - 综合地块档案、病虫害历史、农事记录、气象条件生成管理建议"""
    now = beijing_now()
    # 1. 获取生长阶段基础建议
    base_advice = get_growth_advice(plot.crop_type, plot.growth_stage)

    # 2. 近期病虫害记录（30天内）
    recent_pests = (RecognitionRecord.query
                    .filter(RecognitionRecord.plot_id == plot.id,
                            RecognitionRecord.user_id == user_id,
                            RecognitionRecord.created_at >= (now - timedelta(days=30)))
                    .order_by(RecognitionRecord.created_at.desc())
                    .all())

    # 3. 近期农事操作（30天内）
    recent_farm = (FarmRecord.query
                   .filter(FarmRecord.plot_id == plot.id,
                           FarmRecord.user_id == user_id,
                           FarmRecord.created_at >= (now - timedelta(days=30)))
                   .order_by(FarmRecord.created_at.desc())
                   .all())

    # 4. 整理病虫害概况
    pest_summary = {}
    for r in recent_pests:
        if r.pest_name and '健康' not in r.pest_name:
            pest_summary[r.pest_name] = pest_summary.get(r.pest_name, 0) + 1

    # 5. 整理农事操作概况
    farm_summary = {}
    for f in recent_farm:
        farm_summary[f.record_type] = farm_summary.get(f.record_type, 0) + 1

    # 6. 天气数据（优先使用和风天气API，失败时降级为模拟值）
    weather_advice = []
    weather_data = {'temperature': 25, 'humidity': 60, 'rainfall': 0, 'source': 'simulated'}
    try:
        loc = format_location_for_api(plot.location) if plot.location else None
        if loc:
            real_weather = get_weather(loc)
        else:
            real_weather = None
        if real_weather:
            weather_data = real_weather
        else:
            weather_data = {
                'temperature': random.choice([28, 32, 18, 22, 35, 10]),
                'humidity': random.choice([60, 75, 85, 45, 90]),
                'rainfall': random.choice([0, 0, 0, 10, 30, 60]),
                'source': 'simulated'
            }
    except Exception:
        weather_data = {
            'temperature': random.choice([28, 32, 18, 22, 35, 10]),
            'humidity': random.choice([60, 75, 85, 45, 90]),
            'rainfall': random.choice([0, 0, 0, 10, 30, 60]),
            'source': 'simulated'
        }
    # 删除多余的 temp_sim/humidity_sim/rainfall_sim 变量，直接使用 weather_data
    weather_alerts = get_weather_alert(weather_data)
    for wa in weather_alerts:
        weather_advice.append(wa['advice'])

    # 7. 生成综合决策建议
    decisions = []

    # 施肥建议
    last_fertilizer_days = None
    for f in recent_farm:
        if f.record_type == '施肥':
            last_fertilizer_days = (now - f.created_at).days
            break
    if base_advice and 'key_points' in base_advice:
        fertilize_keywords = ['追肥', '施肥', '基肥', '肥']
        has_fertilize_advice = any(any(kw in kp for kw in fertilize_keywords) for kp in base_advice['key_points'])
        if has_fertilize_advice:
            if last_fertilizer_days is None or last_fertilizer_days > 15:
                decisions.append({
                    'type': '施肥',
                    'icon': 'bi-droplet',
                    'priority': 'high',
                    'advice': f'当前处于{plot.growth_stage}，建议及时追肥。'
                              f'上次施肥距今{"未知" if last_fertilizer_days is None else str(last_fertilizer_days) + "天"}。',
                    'detail': base_advice.get('advice', '')
                })
            else:
                decisions.append({
                    'type': '施肥',
                    'icon': 'bi-droplet',
                    'priority': 'normal',
                    'advice': f'上次施肥距今{last_fertilizer_days}天，按计划进行下一次追肥即可。',
                    'detail': base_advice.get('advice', '')
                })
        elif last_fertilizer_days is not None and last_fertilizer_days > 20:
            decisions.append({
                'type': '施肥',
                'icon': 'bi-droplet',
                'priority': 'normal',
                'advice': f'上次施肥距今{last_fertilizer_days}天，建议评估是否需要补充追肥。',
                'detail': ''
            })

    # 灌溉建议
    last_irrigation_days = None
    for f in recent_farm:
        if f.record_type == '灌溉':
            last_irrigation_days = (now - f.created_at).days
            break
    weather_dry = any('干旱' in w for w in weather_advice)
    weather_hot = any('高温' in w for w in weather_advice)
    irrigation_keywords = ['灌溉', '灌水', '浇水', '水分', '墒情']
    needs_irrigation = False
    if base_advice:
        needs_irrigation = any(any(kw in kp for kw in irrigation_keywords) for kp in (base_advice.get('key_points', []) + base_advice.get('risk_warnings', [])))

    if weather_dry or weather_hot or (needs_irrigation and (last_irrigation_days is None or last_irrigation_days > 7)):
        irrigation_advice = '当前需关注灌溉'
        irrig_priority = 'high'
        if weather_dry:
            irrigation_advice += '，近期无有效降雨，土壤可能缺水'
        if weather_hot:
            irrigation_advice += '，高温天气蒸发量大'
        if last_irrigation_days:
            irrigation_advice += f'，距上次灌溉已{last_irrigation_days}天'
        decisions.append({
            'type': '灌溉',
            'icon': 'bi-water',
            'priority': irrig_priority,
            'advice': irrigation_advice + '。',
            'detail': '建议早晨或傍晚进行灌溉，避免高温时段浇水。采用滴灌或沟灌方式，保持土壤湿润但不积水。'
        })
    elif last_irrigation_days and last_irrigation_days > 5:
        decisions.append({
            'type': '灌溉',
            'icon': 'bi-water',
            'priority': 'normal',
            'advice': f'距上次灌溉已{last_irrigation_days}天，请根据土壤墒情决定是否灌溉。',
            'detail': ''
        })

    # 病虫害防控建议
    if pest_summary:
        pest_list = '、'.join([f"{name}({count}次)" for name, count in sorted(pest_summary.items(), key=lambda x: -x[1])])
        decisions.append({
            'type': '病虫害防控',
            'icon': 'bi-bug',
            'priority': 'high' if sum(pest_summary.values()) >= 3 else 'normal',
            'advice': f'近30天检出病虫害：{pest_list}。请针对性防治。',
            'detail': f'建议交替使用不同作用机制的药剂，防止产生抗药性。重点关注已检出的病虫害，定期巡查监测。'
                      f'{"根据病害类型选择保护性杀菌剂或治疗性杀菌剂，虫害优先选用生物农药。" if sum(pest_summary.values()) > 0 else ""}'
        })
    else:
        last_pest = (RecognitionRecord.query
                     .filter(RecognitionRecord.plot_id == plot.id,
                             RecognitionRecord.user_id == user_id)
                     .order_by(RecognitionRecord.created_at.desc())
                     .first())
        if last_pest and '健康' not in last_pest.pest_name:
            decisions.append({
                'type': '病虫害防控',
                'icon': 'bi-shield-check',
                'priority': 'normal',
                'advice': '近期未检出新病虫害，但历史上曾发生。建议继续保持监测。',
                'detail': '定期巡查叶片、茎秆和果实，发现异常及时识别处理。'
            })
        else:
            decisions.append({
                'type': '病虫害防控',
                'icon': 'bi-shield-check',
                'priority': 'low',
                'advice': '近期无病虫害发生，保持常规监测即可。',
                'detail': '注意预防性管理，关注天气变化对病虫害发生的影响。'
            })

    # 巡田管理建议
    last_inspect_days = None
    for f in recent_farm:
        if f.record_type == '巡田':
            last_inspect_days = (now - f.created_at).days
            break
    if last_inspect_days is None or last_inspect_days > 7:
        inspect_advice = '建议近期安排巡田检查'
        if base_advice and base_advice.get('risk_warnings'):
            inspect_advice += '，重点关注：' + '；'.join(base_advice['risk_warnings'][:3])
        decisions.append({
            'type': '巡田',
            'icon': 'bi-eye',
            'priority': 'high' if (last_inspect_days is None or last_inspect_days > 14) else 'normal',
            'advice': inspect_advice + ('。' if not inspect_advice.endswith('。') else ''),
            'detail': '巡田时注意观察叶片颜色、形态变化，检查有无病斑、虫卵，记录异常情况。'
        })
    else:
        decisions.append({
            'type': '巡田',
            'icon': 'bi-eye',
            'priority': 'normal',
            'advice': f'距上次巡田{last_inspect_days}天，按计划进行常规巡查即可。',
            'detail': '保持定期监测频率，建议每5-7天巡田一次。'
        })

    # 天气相关建议
    if weather_advice:
        decisions.append({
            'type': '气象提醒',
            'icon': 'bi-cloud-sun',
            'priority': 'high' if any('暴雨' in w or '低温' in w for w in weather_advice) else 'normal',
            'advice': '；'.join(weather_advice),
            'detail': f'当前{weather_data.get("source", "模拟") == "qweather" and "实时" or "模拟"}气象：温度{weather_data["temperature"]}℃，湿度{weather_data["humidity"]}%，降雨{weather_data["rainfall"]}mm。'
                      f'{"数据来源：和风天气" if weather_data.get("source") == "qweather" else "请结合当地实际天气情况调整农事安排。"}'
        })

    # 8. 统计摘要
    total_pest_count = sum(pest_summary.values())
    total_farm_count = len(recent_farm)

    # 排序：高优先级在前
    priority_order = {'high': 0, 'normal': 1, 'low': 2}
    decisions.sort(key=lambda d: priority_order.get(d['priority'], 99))

    return {
        'plot': plot,
        'base_advice': base_advice,
        'decisions': decisions,
        'pest_summary': pest_summary,
        'farm_summary': farm_summary,
        'total_pest_count': total_pest_count,
        'total_farm_count': total_farm_count,
        'weather_data': weather_data,
        'weather_alerts': weather_alerts,
    }


def simulate_recognition(image_path, plot):
    """模拟AI识别过程 - 根据地块作物类型模拟识别结果"""
    crop = plot.crop_type
    # 找出该作物相关的病虫害
    candidates = []
    for name, info in PEST_KNOWLEDGE_BASE.items():
        if crop in info.get('crops', []):
            candidates.append((name, info))

    if not candidates:
        # 如果没有特定作物的病虫害，随机选一个
        candidates = list(PEST_KNOWLEDGE_BASE.items())

    # 模拟识别结果
    pest_name, pest_info = random.choice(candidates)
    confidence = round(random.uniform(0.72, 0.96), 2)
    alert_cfg = get_config('alert')
    review_threshold = alert_cfg.get('high_confidence', 0.80)
    needs_review = confidence < review_threshold

    treatment_parts = []
    if pest_info.get('treatment'):
        t = pest_info['treatment']
        if t.get('chemical'):
            treatment_parts.append(f"【化学防治】{t['chemical']}")
        if t.get('biological'):
            treatment_parts.append(f"【生物防治】{t['biological']}")
        if t.get('measures'):
            treatment_parts.append(f"【防治措施】\n{t['measures']}")
    treatment = '\n\n'.join(treatment_parts)

    return {
        'pest_name': pest_name,
        'confidence': confidence,
        'symptoms': pest_info.get('symptoms', ''),
        'cause': pest_info.get('cause', ''),
        'treatment': treatment,
        'prevention': pest_info.get('prevention', ''),
        'review_interval': pest_info.get('review_interval', ''),
        'needs_review': needs_review
    }


# ============================
# 首页 & 认证路由
# ============================

@app.route('/')
def index():
    if current_user.is_authenticated:
        return redirect(url_for('dashboard'))
    return render_template('index.html')


@app.route('/login', methods=['GET', 'POST'])
def login():
    if current_user.is_authenticated:
        return redirect(url_for('dashboard'))
    if request.method == 'POST':
        username = request.form.get('username', '').strip()
        password = request.form.get('password', '')
        user = User.query.filter_by(username=username).first()
        if user and user.check_password(password):
            login_user(user)
            next_page = request.args.get('next')
            flash('登录成功！', 'success')
            return redirect(next_page or url_for('dashboard'))
        flash('用户名或密码错误，请重试。', 'danger')
    return render_template('login.html')


@app.route('/register', methods=['GET', 'POST'])
def register():
    if current_user.is_authenticated:
        return redirect(url_for('dashboard'))
    if request.method == 'POST':
        username = request.form.get('username', '').strip()
        password = request.form.get('password', '')
        confirm = request.form.get('confirm_password', '')
        nickname = request.form.get('nickname', '').strip()
        phone = request.form.get('phone', '').strip()

        if not username or not password:
            flash('用户名和密码不能为空。', 'danger')
            return render_template('register.html')
        if password != confirm:
            flash('两次密码输入不一致。', 'danger')
            return render_template('register.html')
        if User.query.filter_by(username=username).first():
            flash('该用户名已被注册。', 'danger')
            return render_template('register.html')

        user = User(username=username, nickname=nickname or username, phone=phone)
        user.set_password(password)
        db.session.add(user)
        db.session.commit()

        # 为新用户创建系统预警
        alert = Alert(
            user_id=user.id,
            alert_type='growth',
            title='欢迎使用智耘云策！',
            content='感谢您注册智耘云策平台。建议您先添加地块信息，然后即可使用AI病虫害识别和种植决策服务。',
            level='info'
        )
        db.session.add(alert)
        db.session.commit()

        flash('注册成功！请登录。', 'success')
        return redirect(url_for('login'))
    return render_template('register.html')


@app.route('/logout')
@login_required
def logout():
    logout_user()
    flash('已退出登录。', 'info')
    return redirect(url_for('index'))


# ============================
# 核心功能路由
# ============================

@app.route('/dashboard')
@login_required
def dashboard():
    """用户仪表盘"""
    plots = Plot.query.filter_by(user_id=current_user.id).all()
    recent_records = (RecognitionRecord.query
                      .filter_by(user_id=current_user.id)
                      .order_by(RecognitionRecord.created_at.desc())
                      .limit(5).all())
    unread_alerts = (Alert.query
                     .filter_by(user_id=current_user.id, is_read=False)
                     .order_by(Alert.created_at.desc())
                     .limit(5).all())
    total_recognitions = RecognitionRecord.query.filter_by(user_id=current_user.id).count()
    total_farm_records = FarmRecord.query.filter_by(user_id=current_user.id).count()

    return render_template('dashboard.html',
                           plots=plots,
                           recent_records=recent_records,
                           unread_alerts=unread_alerts,
                           total_recognitions=total_recognitions,
                           total_farm_records=total_farm_records)


# ---- 地块管理 ----

@app.route('/plots')
@login_required
def plot_list():
    plots = Plot.query.filter_by(user_id=current_user.id).order_by(Plot.created_at.desc()).all()
    return render_template('plots.html', plots=plots, crop_types=CROP_TYPES)


@app.route('/plots/add', methods=['GET', 'POST'])
@login_required
def plot_add():
    if request.method == 'POST':
        name = request.form.get('name', '').strip()
        crop_type = request.form.get('crop_type', '').strip() or '未知'
        area = request.form.get('area', 0, type=float)
        location = request.form.get('location', '').strip()

        if not name or area <= 0:
            flash('请正确填写地块信息。', 'danger')
            return render_template('plot_form.html', crop_types=CROP_TYPES)

        plot = Plot(
            user_id=current_user.id,
            name=name,
            crop_type=crop_type,
            area=area,
            location=location
        )
        db.session.add(plot)
        db.session.commit()
        flash(f'地块 "{name}" 创建成功！', 'success')
        return redirect(url_for('plot_list'))
    return render_template('plot_form.html', crop_types=CROP_TYPES)


@app.route('/plots/<int:plot_id>/edit', methods=['GET', 'POST'])
@login_required
def plot_edit(plot_id):
    plot = Plot.query.filter_by(id=plot_id, user_id=current_user.id).first_or_404()
    if request.method == 'POST':
        plot.name = request.form.get('name', plot.name).strip()
        plot.crop_type = request.form.get('crop_type', plot.crop_type).strip() or '未知'
        plot.area = request.form.get('area', plot.area, type=float)
        plot.location = request.form.get('location', plot.location).strip()
        plot.growth_stage = request.form.get('growth_stage', plot.growth_stage)
        db.session.commit()
        flash('地块信息已更新。', 'success')
        return redirect(url_for('plot_list'))
    return render_template('plot_form.html', plot=plot, crop_types=CROP_TYPES, growth_stages=GROWTH_STAGES)


@app.route('/plots/<int:plot_id>/delete', methods=['POST'])
@login_required
def plot_delete(plot_id):
    plot = Plot.query.filter_by(id=plot_id, user_id=current_user.id).first_or_404()
    db.session.delete(plot)
    db.session.commit()
    flash('地块已删除。', 'info')
    return redirect(url_for('plot_list'))


# ---- 种植决策 ----

def _save_weather_alerts(plot, weather_alerts, user_id):
    """将气象预警写入数据库（避免当天同一地块同一类型重复写入）"""
    now = beijing_now()
    today_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    today_end = today_start + timedelta(days=1)

    for wa in weather_alerts:
        alert_type = wa.get('type', '气象预警')
        level = wa.get('level', 'warning')

        # 检查当天是否已存在同地块同类预警
        existing = Alert.query.filter(
            Alert.user_id == user_id,
            Alert.plot_id == plot.id,
            Alert.alert_type == 'weather',
            Alert.title.like(f'%{alert_type}%'),
            Alert.created_at >= today_start,
            Alert.created_at < today_end
        ).first()

        if existing:
            continue  # 已有当天预警，不重复写入

        alert = Alert(
            user_id=user_id,
            plot_id=plot.id,
            alert_type='weather',
            title=f'{plot.name} - {alert_type}',
            content=f'地块"{plot.name}"气象提醒：{alert_type}。{wa.get("advice", "")}',
            level=level
        )
        db.session.add(alert)

    if weather_alerts:
        db.session.commit()


@app.route('/planting')
@login_required
def planting():
    """种植决策总览 - 展示所有地块的管理建议"""
    plots = Plot.query.filter_by(user_id=current_user.id).all()
    if not plots:
        flash('请先添加地块后再查看种植决策建议。', 'warning')
        return redirect(url_for('plot_add'))

    decisions = []
    for plot in plots:
        decision = generate_planting_decision(plot, current_user.id)
        decisions.append(decision)
        # 将气象预警写入数据库
        _save_weather_alerts(plot, decision.get('weather_alerts', []), current_user.id)

    return render_template('planting.html', decisions=decisions)


@app.route('/planting/<int:plot_id>')
@login_required
def planting_detail(plot_id):
    """单个地块的详细种植决策"""
    plot = Plot.query.filter_by(id=plot_id, user_id=current_user.id).first_or_404()
    decision = generate_planting_decision(plot, current_user.id)
    # 将气象预警写入数据库
    _save_weather_alerts(plot, decision.get('weather_alerts', []), current_user.id)
    return render_template('planting_detail.html', decision=decision)


# ---- AI病虫害识别 ----

@app.route('/recognize')
@login_required
def recognize():
    plots = Plot.query.filter_by(user_id=current_user.id).all()
    if not plots:
        flash('请先添加地块后再进行识别。', 'warning')
        return redirect(url_for('plot_add'))
    return render_template('recognize.html', plots=plots)


@app.route('/recognize/upload', methods=['POST'])
@login_required
def recognize_upload():
    plot_id = request.form.get('plot_id', type=int)
    plot = Plot.query.filter_by(id=plot_id, user_id=current_user.id).first()
    if not plot:
        flash('请选择有效的地块。', 'danger')
        return redirect(url_for('recognize'))

    if 'image' not in request.files:
        flash('请上传图片。', 'danger')
        return redirect(url_for('recognize'))

    file = request.files['image']
    if file.filename == '':
        flash('请选择要上传的图片。', 'danger')
        return redirect(url_for('recognize'))

    if not allowed_file(file.filename):
        flash('只支持 PNG、JPG、JPEG、GIF、BMP 格式的图片。', 'danger')
        return redirect(url_for('recognize'))

    # 保存图片
    ext = file.filename.rsplit('.', 1)[1].lower()
    filename = f"{uuid.uuid4().hex}_{current_user.id}.{ext}"
    filepath = os.path.join(app.config['UPLOAD_FOLDER'], filename)
    file.save(filepath)

    # 校验文件是否为真实图片（防录像/非图片文件伪装后缀名上传）
    if not validate_image(filepath):
        os.remove(filepath)
        flash('上传的文件不是有效的图片格式，请上传 JPG、PNG、BMP 等格式的图片。', 'danger')
        return redirect(url_for('recognize'))

    # 读取预警配置
    alert_cfg = get_config('alert')
    low_conf = alert_cfg.get('low_confidence', 0.30)
    high_conf = alert_cfg.get('high_confidence', 0.80)
    auto_review = alert_cfg.get('auto_review', True)
    alert_enabled = alert_cfg.get('alert_notification', True)

    # 尝试使用真实AI模型识别，失败则回退到模拟
    try:
        detection = detect_pest(filepath)
        pest_name = detection['pest_name']
        pest_name_en = detection.get('pest_name_en', '')
        confidence = detection['confidence']
        needs_review = confidence < high_conf

        # 从知识库获取病虫害详情（优先中文名，再试英文名）
        pest_info = get_pest_by_name(pest_name)
        if not pest_info and pest_name_en:
            pest_info = get_pest_by_name(pest_name_en)
        # 如果"叶片"结尾的中文名没匹配上，去掉"叶片"再试
        if not pest_info and pest_name.endswith('叶片'):
            pest_info = get_pest_by_name(pest_name[:-2])
        if not pest_info and pest_name.endswith('叶片'):
            pest_info = get_pest_by_name(pest_name.replace('叶片', ''))
        if not pest_info:
            # 如果模型识别的类别不在知识库中，也生成基本记录
            pest_info = {
                "name": pest_name,
                "symptoms": "AI模型已识别，请查阅相关知识库获取详细症状信息。",
                "cause": "",
                "treatment": "请咨询当地农技人员进行防治。",
                "prevention": "请咨询当地农技人员获取预防建议。",
                "review_interval": "建议7天后复查",
            }
    except FileNotFoundError:
        # 模型文件不存在时回退到模拟识别
        flash('AI模型尚未配置，已使用模拟识别模式。', 'warning')
        result = simulate_recognition(filepath, plot)
        pest_name = result['pest_name']
        confidence = result['confidence']
        needs_review = result['needs_review']
        pest_info = result
    except Exception as e:
        flash(f'AI识别出错: {str(e)}，已使用模拟识别。', 'warning')
        result = simulate_recognition(filepath, plot)
        pest_name = result['pest_name']
        confidence = result['confidence']
        needs_review = result['needs_review']
        pest_info = result

    # 处理 treatment 字段，如果是字典则转换为字符串
    treatment = pest_info.get('treatment', '')
    if isinstance(treatment, dict):
        treatment_parts = []
        if treatment.get('chemical'):
            treatment_parts.append(f"【化学防治】{treatment['chemical']}")
        if treatment.get('biological'):
            treatment_parts.append(f"【生物防治】{treatment['biological']}")
        if treatment.get('measures'):
            treatment_parts.append(f"【防治措施】\n{treatment['measures']}")
        treatment = '\n\n'.join(treatment_parts)

    # 自动复核：高置信度且开启自动复核时直接通过
    reviewed = False
    if auto_review and confidence >= high_conf:
        reviewed = True

    # 保存识别记录
    record = RecognitionRecord(
        user_id=current_user.id,
        plot_id=plot.id,
        image_path=f'uploads/{filename}',
        pest_name=pest_name,
        confidence=confidence,
        symptoms=pest_info.get('symptoms', ''),
        treatment=treatment,
        prevention=pest_info.get('prevention', ''),
        review_interval=pest_info.get('review_interval', '建议7天后复查'),
        needs_review=needs_review,
        reviewed=reviewed
    )
    db.session.add(record)

    # 如果开启了预警通知且置信度达到最低阈值，生成预警
    if alert_enabled and confidence >= low_conf and pest_name and pest_name != "未识别到病虫害":
        is_healthy = any(keyword in pest_name for keyword in ['健康', 'healthy', 'Healthy', '无病害'])
        if is_healthy:
            alert = Alert(
                user_id=current_user.id,
                plot_id=plot.id,
                alert_type='growth',
                title=f'{plot.name} - 作物状态良好',
                content=(f'在地块"{plot.name}"中识别到{pest_name}'
                         f'（置信度{confidence:.0%}）。'
                         f'当前作物生长状态良好，请继续保持日常管理。'),
                level='info'
            )
        else:
            alert = Alert(
                user_id=current_user.id,
                plot_id=plot.id,
                alert_type='pest',
                title=f'{plot.name} - 发现{pest_name}',
                content=(f'在地块"{plot.name}"中识别到{pest_name}'
                         f'（置信度{confidence:.0%}）。'
                         f'请及时查看防治建议并采取相应措施。'),
                level='danger' if confidence >= high_conf else 'warning'
            )
        db.session.add(alert)

    db.session.flush()  # 先获取 record.id

    # 扩散风险评估（排除健康状态）
    is_healthy = any(kw in pest_name for kw in ['健康', 'healthy', 'Healthy', '无病害'])
    if not is_healthy and alert_enabled:
        spread_risk = assess_spread_risk(pest_name, record, current_user.id)
        if spread_risk['level'] in ('high', 'medium'):
            risk_content = (
                f'在地块"{plot.name}"识别到 {pest_name}（置信度{confidence:.0%}）。\n'
                f'【扩散风险评估】{spread_risk["level_label"]}\n'
            )
            for factor in spread_risk['factors']:
                risk_content += f'  · {factor}\n'
            risk_content += f'\n{spread_risk["re_inspection"]}'

            spread_alert = Alert(
                user_id=current_user.id,
                plot_id=plot.id,
                alert_type='pest',
                title=f'⚠️ 扩散风险提醒：{plot.name} - {pest_name}',
                content=risk_content,
                level='danger' if spread_risk['level'] == 'high' else 'warning'
            )
            db.session.add(spread_alert)

    db.session.commit()

    return redirect(url_for('recognize_result', record_id=record.id))


@app.route('/recognize/batch-upload', methods=['POST'])
@login_required
def recognize_batch_upload():
    """批量上传识别"""
    plot_id = request.form.get('plot_id', type=int)
    plot = Plot.query.filter_by(id=plot_id, user_id=current_user.id).first()
    if not plot:
        flash('请选择有效的地块。', 'danger')
        return redirect(url_for('recognize'))

    if 'images' not in request.files:
        flash('请上传图片。', 'danger')
        return redirect(url_for('recognize'))

    files = request.files.getlist('images')
    if not files or files[0].filename == '':
        flash('请选择要上传的图片。', 'danger')
        return redirect(url_for('recognize'))

    # 读取预警配置
    alert_cfg = get_config('alert')
    low_conf = alert_cfg.get('low_confidence', 0.30)
    high_conf = alert_cfg.get('high_confidence', 0.80)
    auto_review = alert_cfg.get('auto_review', True)
    alert_enabled = alert_cfg.get('alert_notification', True)

    record_ids = []
    errors = 0
    invalid_count = 0  # 非图片格式文件数
    has_pest_alert = False  # 标记是否有病虫害需预警

    for file in files:
        if not allowed_file(file.filename):
            errors += 1
            continue

        ext = file.filename.rsplit('.', 1)[1].lower()
        filename = f"{uuid.uuid4().hex}_{current_user.id}.{ext}"
        filepath = os.path.join(app.config['UPLOAD_FOLDER'], filename)
        file.save(filepath)

        # 校验是否为真实图片（防录像等非图片文件）
        if not validate_image(filepath):
            os.remove(filepath)
            invalid_count += 1
            continue

        try:
            detection = detect_pest(filepath)
            pest_name = detection['pest_name']
            confidence = detection['confidence']
            needs_review = confidence < high_conf

            pest_info = get_pest_by_name(pest_name)
            if not pest_info:
                pest_info = {
                    "name": pest_name,
                    "symptoms": "AI模型已识别，请查阅相关知识库获取详细症状信息。",
                    "cause": "",
                    "treatment": "请咨询当地农技人员进行防治。",
                    "prevention": "请咨询当地农技人员获取预防建议。",
                    "review_interval": "建议7天后复查",
                }

            treatment = pest_info.get('treatment', '')
            if isinstance(treatment, dict):
                treatment_parts = []
                if treatment.get('chemical'):
                    treatment_parts.append(f"【化学防治】{treatment['chemical']}")
                if treatment.get('biological'):
                    treatment_parts.append(f"【生物防治】{treatment['biological']}")
                if treatment.get('measures'):
                    treatment_parts.append(f"【防治措施】\n{treatment['measures']}")
                treatment = '\n\n'.join(treatment_parts)

            # 自动复核
            reviewed = False
            if auto_review and confidence >= high_conf:
                reviewed = True

            # 标记是否需要生成预警
            if alert_enabled and confidence >= low_conf and pest_name and pest_name != "未识别到病虫害":
                is_healthy = any(keyword in pest_name for keyword in ['健康', 'healthy', 'Healthy', '无病害'])
                if not is_healthy:
                    has_pest_alert = True

            record = RecognitionRecord(
                user_id=current_user.id,
                plot_id=plot.id,
                image_path=f'uploads/{filename}',
                pest_name=pest_name,
                confidence=confidence,
                symptoms=pest_info.get('symptoms', ''),
                treatment=treatment,
                prevention=pest_info.get('prevention', ''),
                review_interval=pest_info.get('review_interval', '建议7天后复查'),
                needs_review=needs_review,
                reviewed=reviewed
            )
            db.session.add(record)
            db.session.flush()
            record_ids.append(record.id)
        except Exception:
            errors += 1
            continue

    # 批量生成一条汇总预警
    if has_pest_alert:
        alert = Alert(
            user_id=current_user.id,
            plot_id=plot.id,
            alert_type='pest',
            title=f'{plot.name} - 批量识别发现病虫害',
            content=(f'在地块"{plot.name}"的批量识别中，'
                     f'共识别 {len(record_ids)} 张图片，'
                     f'发现病虫害风险。'
                     f'请查看识别详情并采取相应措施。'),
            level='warning'
        )
        db.session.add(alert)

    db.session.commit()

    flash(f'批量识别完成！成功识别 {len(record_ids)} 张图片。', 'success')
    if errors:
        flash(f'{errors} 张图片上传失败（格式不支持）。', 'warning')
    if invalid_count:
        flash(f'{invalid_count} 个文件不是有效的图片格式（录像等非图片文件已被过滤）。', 'danger')

    if len(record_ids) == 1:
        return redirect(url_for('recognize_result', record_id=record_ids[0]))
    return redirect(url_for('recognize_batch_result', ids=','.join(str(i) for i in record_ids)))


@app.route('/recognize/batch-result')
@login_required
def recognize_batch_result():
    """批量识别结果页"""
    ids_str = request.args.get('ids', '')
    record_ids = [int(i) for i in ids_str.split(',') if i.isdigit()]
    records = RecognitionRecord.query.filter(
        RecognitionRecord.id.in_(record_ids),
        RecognitionRecord.user_id == current_user.id
    ).all()
    if not records:
        flash('未找到识别记录。', 'warning')
        return redirect(url_for('recognize'))
    return render_template('batch_results.html', records=records)


@app.route('/recognize/result/<int:record_id>')
@login_required
def recognize_result(record_id):
    record = RecognitionRecord.query.filter_by(id=record_id, user_id=current_user.id).first_or_404()
    plot = Plot.query.get(record.plot_id)
    # 扩散风险评估
    spread_risk = assess_spread_risk(record.pest_name, record, current_user.id)
    # 构建AI聊天上下文
    chat_context = {
        'pest_name': record.pest_name,
        'crop_type': plot.crop_type if plot else '未知',
        'confidence': record.confidence,
        'symptoms': record.symptoms,
        'plot_name': plot.name if plot else '未知',
        'treatment': record.treatment,
        'prevention': record.prevention,
    }
    # 获取种植建议
    growth_advice = get_growth_advice(plot.crop_type, plot.growth_stage) if plot else None
    return render_template('result.html', record=record, plot=plot, growth_advice=growth_advice, chat_context=chat_context, spread_risk=spread_risk)


@app.route('/recognize/result/<int:record_id>/report')
@login_required
def recognize_report(record_id):
    """识别报告（打印友好版）"""
    record = RecognitionRecord.query.filter_by(id=record_id, user_id=current_user.id).first_or_404()
    plot = Plot.query.get(record.plot_id)
    return render_template('report.html', record=record, plot=plot)


@app.route('/recognize/result/<int:record_id>/pdf')
@login_required
def recognize_report_pdf(record_id):
    """导出真正的PDF报告文件"""
    record = RecognitionRecord.query.filter_by(id=record_id, user_id=current_user.id).first_or_404()
    plot = Plot.query.get(record.plot_id)
    pdf_bytes = generate_recognize_report(record, plot)
    filename = f'病虫害识别报告_{record.pest_name}_{record.created_at.strftime("%Y%m%d")}.pdf'
    return send_file(
        BytesIO(pdf_bytes),
        mimetype='application/pdf',
        as_attachment=True,
        download_name=filename
    )


@app.route('/recognize/history')
@login_required
def recognize_history():
    page = request.args.get('page', 1, type=int)
    records = (RecognitionRecord.query
               .filter_by(user_id=current_user.id)
               .order_by(RecognitionRecord.created_at.desc())
               .paginate(page=page, per_page=10, error_out=False))

    # 为每条记录计算扩散风险（仅针对当前页，避免全表扫描）
    record_risks = {}
    for record in records.items:
        risk = assess_spread_risk(record.pest_name, record, current_user.id)
        if risk['has_risk']:
            record_risks[record.id] = risk

    return render_template('recognize_history.html', records=records, record_risks=record_risks)


@app.route('/gallery')
@login_required
def gallery():
    """图片库 - 查看所有识别图片"""
    page = request.args.get('page', 1, type=int)
    pest_filter = request.args.get('pest', '')
    query = RecognitionRecord.query.filter_by(user_id=current_user.id)

    if pest_filter:
        query = query.filter(RecognitionRecord.pest_name.contains(pest_filter))

    records = (query
               .order_by(RecognitionRecord.created_at.desc())
               .paginate(page=page, per_page=12, error_out=False))

    # 获取所有病虫害名称用于筛选
    all_pests = db.session.query(RecognitionRecord.pest_name).filter(
        RecognitionRecord.user_id == current_user.id,
        RecognitionRecord.pest_name.isnot(None)
    ).distinct().all()
    pest_names = sorted(set(p[0] for p in all_pests if p[0]))

    return render_template('gallery.html', records=records, pest_names=pest_names, pest_filter=pest_filter)


@app.route('/recognize/<int:record_id>/delete', methods=['POST'])
@login_required
def recognize_delete(record_id):
    record = RecognitionRecord.query.filter_by(id=record_id, user_id=current_user.id).first_or_404()
    db.session.delete(record)
    db.session.commit()
    flash('识别记录已删除。', 'info')
    return redirect(url_for('recognize_history'))


# ---- 农事记录 ----

@app.route('/records')
@login_required
def farm_records():
    plot_id = request.args.get('plot_id', type=int)
    query = FarmRecord.query.filter_by(user_id=current_user.id)
    if plot_id:
        query = query.filter_by(plot_id=plot_id)
    records = query.order_by(FarmRecord.created_at.desc()).all()
    plots = Plot.query.filter_by(user_id=current_user.id).all()
    return render_template('farm_records.html', records=records, plots=plots, current_plot_id=plot_id)


@app.route('/records/add', methods=['GET', 'POST'])
@login_required
def farm_record_add():
    plots = Plot.query.filter_by(user_id=current_user.id).all()
    if not plots:
        flash('请先添加地块。', 'warning')
        return redirect(url_for('plot_add'))

    if request.method == 'POST':
        plot_id = request.form.get('plot_id', type=int)
        record_type = request.form.get('record_type', '').strip()
        description = request.form.get('description', '').strip()
        amount = request.form.get('amount', '').strip()
        notes = request.form.get('notes', '').strip()

        record = FarmRecord(
            user_id=current_user.id,
            plot_id=plot_id,
            record_type=record_type,
            description=description,
            amount=amount,
            notes=notes
        )
        db.session.add(record)
        db.session.commit()
        flash('农事记录已添加。', 'success')
        return redirect(url_for('farm_records'))
    return render_template('farm_record_form.html', plots=plots)


@app.route('/records/<int:record_id>/delete', methods=['POST'])
@login_required
def farm_record_delete(record_id):
    record = FarmRecord.query.filter_by(id=record_id, user_id=current_user.id).first_or_404()
    db.session.delete(record)
    db.session.commit()
    flash('农事记录已删除。', 'info')
    return redirect(url_for('farm_records'))


@app.route('/records/export')
@login_required
def farm_records_export():
    """导出年度农事台账为 Excel"""
    import openpyxl
    from openpyxl.styles import Font, PatternFill, Alignment, Border, Side

    year = request.args.get('year', type=int)
    if not year:
        year = beijing_now().year

    plot_id = request.args.get('plot_id', type=int)

    query = FarmRecord.query.filter_by(user_id=current_user.id)
    if plot_id:
        query = query.filter_by(plot_id=plot_id)
    # 按年份过滤
    start_date = datetime(year, 1, 1)
    end_date = datetime(year + 1, 1, 1)
    records = (query
               .filter(FarmRecord.created_at >= start_date,
                       FarmRecord.created_at < end_date)
               .order_by(FarmRecord.created_at.desc())
               .all())

    # 生成 Excel
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = f'{year}年农事台账'

    # 标题行样式
    header_font = Font(name='微软雅黑', bold=True, color='FFFFFF', size=11)
    header_fill = PatternFill(start_color='198754', end_color='198754', fill_type='solid')
    header_align = Alignment(horizontal='center', vertical='center', wrap_text=True)
    thin_border = Border(
        left=Side(style='thin'),
        right=Side(style='thin'),
        top=Side(style='thin'),
        bottom=Side(style='thin')
    )

    # 表头
    headers = ['序号', '日期', '地块', '操作类型', '操作内容', '用量', '备注']
    for col, header in enumerate(headers, 1):
        cell = ws.cell(row=1, column=col, value=header)
        cell.font = header_font
        cell.fill = header_fill
        cell.alignment = header_align
        cell.border = thin_border

    # 数据行
    data_font = Font(name='微软雅黑', size=10)
    data_align = Alignment(vertical='center', wrap_text=True)
    for i, record in enumerate(records, 1):
        row = i + 1
        values = [
            i,
            record.created_at.strftime('%Y-%m-%d %H:%M'),
            record.plot.name if record.plot else '--',
            record.record_type,
            record.description or '',
            record.amount or '',
            record.notes or ''
        ]
        for col, val in enumerate(values, 1):
            cell = ws.cell(row=row, column=col, value=val)
            cell.font = data_font
            cell.alignment = data_align
            cell.border = thin_border

    # 列宽
    widths = [6, 18, 15, 10, 30, 15, 20]
    for i, w in enumerate(widths, 1):
        ws.column_dimensions[openpyxl.utils.get_column_letter(i)].width = w

    # 汇总信息
    summary_row = len(records) + 3
    ws.cell(row=summary_row, column=1, value=f'{year}年农事台账汇总').font = Font(name='微软雅黑', bold=True, size=12)
    ws.cell(row=summary_row + 1, column=1, value=f'总记录数: {len(records)} 条')
    ws.cell(row=summary_row + 2, column=1, value=f'导出时间: {beijing_now().strftime("%Y-%m-%d %H:%M")}')

    # 输出
    filename = f'农事台账_{year}年.xlsx'
    output = BytesIO()
    wb.save(output)
    output.seek(0)

    from flask import send_file
    return send_file(
        output,
        mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        as_attachment=True,
        download_name=filename
    )




# ---- 病虫害历史分析 ----

@app.route('/analysis/pest-history')
@login_required
def pest_history():
    """病虫害历史分析页面"""
    plots = Plot.query.filter_by(user_id=current_user.id).all()
    # 获取所有可用的年份
    years = db.session.query(db.func.strftime('%Y', RecognitionRecord.created_at)).filter(
        RecognitionRecord.user_id == current_user.id
    ).distinct().all()
    year_list = sorted(set(int(y[0]) for y in years if y[0]), reverse=True)
    return render_template('pest_analysis.html', plots=plots, year_list=year_list)


@app.route('/api/analysis/pest-history')
@login_required
def api_pest_history():
    """病虫害历史分析API"""
    year = request.args.get('year', type=int)
    plot_id = request.args.get('plot_id', type=int)
    now = beijing_now()

    if not year:
        year = now.year

    start_date = datetime(year, 1, 1)
    end_date = datetime(year + 1, 1, 1)

    query = RecognitionRecord.query.filter(
        RecognitionRecord.user_id == current_user.id,
        RecognitionRecord.created_at >= start_date,
        RecognitionRecord.created_at < end_date
    )
    if plot_id:
        query = query.filter_by(plot_id=plot_id)

    records = query.order_by(RecognitionRecord.created_at.asc()).all()

    # 1. 月度病虫害发生趋势
    monthly_data = {}
    for m in range(1, 13):
        monthly_data[m] = {'total': 0, 'pests': {}}
    for r in records:
        if r.pest_name and '健康' not in r.pest_name:
            m = r.created_at.month
            monthly_data[m]['total'] += 1
            name = r.pest_name
            monthly_data[m]['pests'][name] = monthly_data[m]['pests'].get(name, 0) + 1

    monthly_labels = [f'{m}月' for m in range(1, 13)]
    monthly_counts = [monthly_data[m]['total'] for m in range(1, 13)]

    # 2. 病虫害类型分布（Top 10）
    pest_type_dist = {}
    for r in records:
        if r.pest_name and '健康' not in r.pest_name:
            pest_type_dist[r.pest_name] = pest_type_dist.get(r.pest_name, 0) + 1
    top_pests = sorted(pest_type_dist.items(), key=lambda x: -x[1])[:10]
    pest_labels = [p[0] for p in top_pests]
    pest_values = [p[1] for p in top_pests]

    # 3. 各地块分布
    plot_dist = {}
    for r in records:
        if r.pest_name and '健康' not in r.pest_name:
            plot_name = r.plot.name if r.plot else '未知'
            plot_dist[plot_name] = plot_dist.get(plot_name, 0) + 1
    plot_labels = list(plot_dist.keys())
    plot_values = list(plot_dist.values())

    # 4. 季度统计
    quarterly = {f'Q{i}': 0 for i in range(1, 5)}
    for r in records:
        if r.pest_name and '健康' not in r.pest_name:
            m = r.created_at.month
            if m <= 3:
                quarterly['Q1'] += 1
            elif m <= 6:
                quarterly['Q2'] += 1
            elif m <= 9:
                quarterly['Q3'] += 1
            else:
                quarterly['Q4'] += 1

    # 5. 健康/病虫害比例
    healthy_count = 0
    pest_count = 0
    for r in records:
        if r.pest_name and '健康' in r.pest_name:
            healthy_count += 1
        elif r.pest_name:
            pest_count += 1

    # 6. 总数统计
    total_records = len(records)
    unique_pests = len(set(r.pest_name for r in records if r.pest_name and '健康' not in r.pest_name))

    return jsonify({
        'monthly_labels': monthly_labels,
        'monthly_counts': monthly_counts,
        'monthly_detail': {str(m): monthly_data[m]['pests'] for m in range(1, 13)},
        'pest_labels': pest_labels,
        'pest_values': pest_values,
        'plot_labels': plot_labels,
        'plot_values': plot_values,
        'quarterly': quarterly,
        'healthy_count': healthy_count,
        'pest_count': pest_count,
        'total_records': total_records,
        'unique_pests': unique_pests
    })


# ---- 预警通知 ----

@app.route('/alerts')
@login_required
def alerts():
    page = request.args.get('page', 1, type=int)
    all_alerts = (Alert.query
                  .filter_by(user_id=current_user.id)
                  .order_by(Alert.created_at.desc())
                  .paginate(page=page, per_page=10, error_out=False))
    return render_template('alerts.html', alerts=all_alerts)


@app.route('/alerts/<int:alert_id>/read', methods=['POST'])
@login_required
def alert_read(alert_id):
    alert = Alert.query.filter_by(id=alert_id, user_id=current_user.id).first_or_404()
    alert.is_read = True
    db.session.commit()
    return jsonify({'status': 'ok'})


@app.route('/alerts/read-all', methods=['POST'])
@login_required
def alert_read_all():
    Alert.query.filter_by(user_id=current_user.id, is_read=False).update({'is_read': True})
    db.session.commit()
    flash('所有预警已标记为已读。', 'info')
    return redirect(url_for('alerts'))


@app.route('/alerts/<int:alert_id>/delete', methods=['POST'])
@login_required
def alert_delete(alert_id):
    alert = Alert.query.filter_by(id=alert_id, user_id=current_user.id).first_or_404()
    db.session.delete(alert)
    db.session.commit()
    flash('预警通知已删除。', 'info')
    return redirect(url_for('alerts'))


@app.route('/alerts/delete-all', methods=['POST'])
@login_required
def alert_delete_all():
    Alert.query.filter_by(user_id=current_user.id).delete()
    db.session.commit()
    flash('所有预警通知已清空。', 'info')
    return redirect(url_for('alerts'))


# ---- 知识库搜索 ----

@app.route('/knowledge')
@login_required
def knowledge():
    query = request.args.get('q', '')
    results = []
    if query:
        results = search_pest(query)
    return render_template('knowledge.html', results=results, query=query, all_pests=PEST_KNOWLEDGE_BASE)


# ---- API: 获取未读预警数 ----

@app.route('/api/unread-alerts')
@login_required
def api_unread_alerts():
    count = Alert.query.filter_by(user_id=current_user.id, is_read=False).count()
    return jsonify({'count': count})


# ---- 数据可视化 - 仪表盘图表数据 ----

@app.route('/api/dashboard/chart-data')
@login_required
def api_dashboard_chart_data():
    """返回仪表盘图表数据"""
    user_id = current_user.id
    now = datetime.utcnow() + timedelta(hours=8)

    # 病虫害分布统计
    records = RecognitionRecord.query.filter_by(user_id=user_id).all()
    pest_dist = {}
    for r in records:
        if r.pest_name:
            n = r.pest_name.replace('叶片', '').strip()
            pest_dist[n] = pest_dist.get(n, 0) + 1

    pest_labels = list(pest_dist.keys())
    pest_values = list(pest_dist.values())

    # 近7天识别趋势
    date_counts = {}
    for i in range(6, -1, -1):
        d = (now - timedelta(days=i)).strftime('%m-%d')
        date_counts[d] = 0
    for r in records:
        d = r.created_at.strftime('%m-%d')
        if d in date_counts:
            date_counts[d] += 1

    trend_labels = list(date_counts.keys())
    trend_values = list(date_counts.values())

    # 各地块识别数量
    plot_dist = {}
    for r in records:
        plot_name = r.plot.name if r.plot else '未知'
        plot_dist[plot_name] = plot_dist.get(plot_name, 0) + 1

    plot_labels = list(plot_dist.keys())
    plot_values = list(plot_dist.values())

    # 农事记录类型分布
    farm_recs = FarmRecord.query.filter_by(user_id=user_id).all()
    farm_dist = {}
    for f in farm_recs:
        farm_dist[f.record_type] = farm_dist.get(f.record_type, 0) + 1

    farm_labels = list(farm_dist.keys())
    farm_values = list(farm_dist.values())

    return jsonify({
        'pest_labels': pest_labels,
        'pest_values': pest_values,
        'trend_labels': trend_labels,
        'trend_values': trend_values,
        'plot_labels': plot_labels,
        'plot_values': plot_values,
        'farm_labels': farm_labels,
        'farm_values': farm_values
    })


# ---- AI助手聊天 ----

@app.route('/api/chat', methods=['POST'])
@login_required
def api_chat():
    """AI助手聊天接口 - 使用DeepSeek"""
    try:
        data = request.get_json(force=True)
        message = (data.get('message') or '').strip()
        context = data.get('context')

        if not message:
            return jsonify({'error': '消息内容不能为空'}), 400

        answer = chat_with_deepseek(message, context)
        return jsonify({'answer': answer})
    except RuntimeError as e:
        return jsonify({'error': str(e)}), 500
    except Exception as e:
        return jsonify({'error': f'AI助手调用失败: {str(e)}'}), 500


# ============================
# 用户中心路由
# ============================

@app.route('/user-center')
@login_required
def user_center():
    """用户中心 - 个人信息管理"""
    user_id = current_user.id
    
    total_recognitions = RecognitionRecord.query.filter_by(user_id=user_id).count()
    total_plots = Plot.query.filter_by(user_id=user_id).count()
    last_record = RecognitionRecord.query.filter_by(user_id=user_id).order_by(RecognitionRecord.created_at.desc()).first()
    
    stats = {
        'total_recognitions': total_recognitions,
        'total_plots': total_plots,
        'last_recognition_time': last_record.created_at.strftime('%Y-%m-%d %H:%M') if last_record else '暂无'
    }
    
    return render_template('user_center.html', user=current_user, stats=stats)


@app.route('/user-center/update-info', methods=['POST'])
@login_required
def update_user_info():
    """更新用户信息"""
    nickname = request.form.get('nickname', '').strip()
    email = request.form.get('email', '').strip()
    phone = request.form.get('phone', '').strip()
    
    if nickname:
        current_user.nickname = nickname
    if email:
        current_user.email = email
    if phone:
        current_user.phone = phone
    
    db.session.commit()
    flash('个人信息更新成功！', 'success')
    return redirect(url_for('user_center'))


@app.route('/user-center/change-password', methods=['POST'])
@login_required
def change_password():
    """修改密码"""
    old_password = request.form.get('old_password', '')
    new_password = request.form.get('new_password', '')
    confirm_password = request.form.get('confirm_password', '')
    
    if not current_user.check_password(old_password):
        flash('当前密码错误！', 'danger')
        return redirect(url_for('user_center'))
    
    if new_password != confirm_password:
        flash('两次输入的密码不一致！', 'danger')
        return redirect(url_for('user_center'))
    
    if len(new_password) < 8:
        flash('新密码长度至少需要8位！', 'danger')
        return redirect(url_for('user_center'))
    
    current_user.set_password(new_password)
    db.session.commit()
    flash('密码修改成功！请重新登录。', 'success')
    logout_user()
    return redirect(url_for('login'))


@app.route('/user-center/delete-account', methods=['POST'])
@login_required
def delete_account():
    """注销账户"""
    password = request.form.get('password', '')
    
    if not current_user.check_password(password):
        flash('密码错误，无法注销账户！', 'danger')
        return redirect(url_for('user_center'))
    
    user_id = current_user.id
    
    RecognitionRecord.query.filter_by(user_id=user_id).delete()
    Plot.query.filter_by(user_id=user_id).delete()
    Alert.query.filter_by(user_id=user_id).delete()
    FarmRecord.query.filter_by(user_id=user_id).delete()
    User.query.filter_by(id=user_id).delete()
    
    db.session.commit()
    
    flash('账户已成功注销。感谢您使用智耘云策！', 'info')
    return redirect(url_for('login'))


# ============================
# 使用指南路由
# ============================

@app.route('/guide')
@login_required
def guide():
    """使用指南页面"""
    return render_template('guide.html')


# ============================
# 管理后台路由
# ============================

@app.route('/admin')
@login_required
def admin_dashboard():
    if current_user.role != 'admin':
        flash('无权限访问管理后台。', 'danger')
        return redirect(url_for('dashboard'))
    total_users = User.query.count()
    total_plots = Plot.query.count()
    total_records = RecognitionRecord.query.count()
    pending_review = RecognitionRecord.query.filter_by(needs_review=True, reviewed=False).count()
    recent_activities = (RecognitionRecord.query
                         .order_by(RecognitionRecord.created_at.desc())
                         .limit(10).all())
    return render_template('admin/dashboard.html',
                           total_users=total_users,
                           total_plots=total_plots,
                           total_records=total_records,
                           pending_review=pending_review,
                           recent_activities=recent_activities)


@app.route('/admin/users')
@login_required
def admin_users():
    if current_user.role != 'admin':
        flash('无权限访问。', 'danger')
        return redirect(url_for('dashboard'))
    users = User.query.order_by(User.created_at.desc()).all()
    return render_template('admin/users.html', users=users)


@app.route('/admin/review')
@login_required
def admin_review():
    if current_user.role != 'admin':
        flash('无权限访问。', 'danger')
        return redirect(url_for('dashboard'))
    pending = (RecognitionRecord.query
               .filter_by(needs_review=True, reviewed=False)
               .order_by(RecognitionRecord.created_at.desc())
               .all())
    return render_template('admin/review.html', records=pending)


@app.route('/admin/review/<int:record_id>/confirm', methods=['POST'])
@login_required
def admin_review_confirm(record_id):
    if current_user.role != 'admin':
        return jsonify({'status': 'error', 'message': '无权限'}), 403
    record = RecognitionRecord.query.get_or_404(record_id)
    record.reviewed = True
    db.session.commit()
    flash('已确认识别结果。', 'success')
    return redirect(url_for('admin_review'))


# ---- 用户管理CRUD ----

@app.route('/admin/users/add', methods=['POST'])
@login_required
def admin_user_add():
    if current_user.role != 'admin':
        flash('无权限访问。', 'danger')
        return redirect(url_for('dashboard'))
    username = request.form.get('username', '').strip()
    password = request.form.get('password', '')
    nickname = request.form.get('nickname', '').strip()
    phone = request.form.get('phone', '').strip()
    email = request.form.get('email', '').strip()
    role = request.form.get('role', 'farmer').strip()

    if not username or not password:
        flash('用户名和密码不能为空。', 'danger')
        return redirect(url_for('admin_users'))
    if User.query.filter_by(username=username).first():
        flash('用户名已存在。', 'danger')
        return redirect(url_for('admin_users'))

    user = User(username=username, nickname=nickname or username, phone=phone, email=email, role=role)
    user.set_password(password)
    db.session.add(user)
    db.session.commit()
    flash(f'用户 "{username}" 创建成功！', 'success')
    return redirect(url_for('admin_users'))


@app.route('/admin/users/<int:user_id>/edit', methods=['POST'])
@login_required
def admin_user_edit(user_id):
    if current_user.role != 'admin':
        flash('无权限访问。', 'danger')
        return redirect(url_for('dashboard'))
    user = User.query.get_or_404(user_id)
    user.nickname = request.form.get('nickname', user.nickname).strip()
    user.phone = request.form.get('phone', user.phone).strip()
    user.email = request.form.get('email', user.email).strip()
    user.role = request.form.get('role', user.role).strip()
    new_password = request.form.get('password', '').strip()
    if new_password:
        user.set_password(new_password)
    db.session.commit()
    flash(f'用户 "{user.username}" 信息已更新。', 'success')
    return redirect(url_for('admin_users'))


@app.route('/admin/users/<int:user_id>/delete', methods=['POST'])
@login_required
def admin_user_delete(user_id):
    if current_user.role != 'admin':
        flash('无权限访问。', 'danger')
        return redirect(url_for('dashboard'))
    user = User.query.get_or_404(user_id)
    if user.username == 'admin':
        flash('不能删除管理员账户。', 'danger')
        return redirect(url_for('admin_users'))
    if user.id == current_user.id:
        flash('不能删除自己的账户。', 'danger')
        return redirect(url_for('admin_users'))
    db.session.delete(user)
    db.session.commit()
    flash(f'用户 "{user.username}" 已删除。', 'info')
    return redirect(url_for('admin_users'))


# ---- 系统监控 ----

@app.route('/admin/monitor')
@login_required
def admin_monitor():
    if current_user.role != 'admin':
        flash('无权限访问。', 'danger')
        return redirect(url_for('dashboard'))
    return render_template('admin/monitor.html')


@app.route('/admin/api/monitor/system')
@login_required
def admin_api_system_monitor():
    if current_user.role != 'admin':
        return jsonify({'error': '无权限'}), 403
    import os as _os
    import shutil
    import time as _time

    info = {}
    # 磁盘使用率
    disk = shutil.disk_usage(_os.path.abspath('.'))
    info['disk_usage'] = round(disk.used / disk.total * 100, 1)
    info['disk_total'] = round(disk.total / (1024**3), 1)
    info['disk_used'] = round(disk.used / (1024**3), 1)

    # CPU 和内存 (尝试使用psutil，不支持则返回模拟值)
    try:
        import psutil
        info['cpu_usage'] = psutil.cpu_percent(interval=0.5)
        mem = psutil.virtual_memory()
        info['memory_usage'] = mem.percent
        info['memory_total'] = round(mem.total / (1024**3), 1)
        info['memory_used'] = round(mem.used / (1024**3), 1)
        boot = _time.time() - psutil.boot_time()
        days = int(boot // 86400)
        hours = int((boot % 86400) // 3600)
        info['uptime'] = f"{days}天{hours}小时"
        info['psutil_available'] = True
    except ImportError:
        info['cpu_usage'] = '-'
        info['memory_usage'] = '-'
        info['memory_total'] = '-'
        info['memory_used'] = '-'
        info['uptime'] = '-'
        info['psutil_available'] = False

    # 总用户数/分析数
    info['total_users'] = User.query.count()
    info['total_records'] = RecognitionRecord.query.count()
    info['total_plots'] = Plot.query.count()
    return jsonify(info)


# ---- 管理后台图表数据 ----

@app.route('/admin/api/chart-data')
@login_required
def admin_api_chart_data():
    if current_user.role != 'admin':
        return jsonify({'error': '无权限'}), 403
    from datetime import datetime, timedelta
    now = datetime.utcnow() + timedelta(hours=8)

    # 最近6个月分析趋势
    monthly_labels = []
    monthly_data = []
    for i in range(5, -1, -1):
        d = now - timedelta(days=30 * i)
        label = f"{d.month}月"
        monthly_labels.append(label)
        month_start = d.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        if i > 0:
            month_end = (now - timedelta(days=30 * (i - 1))).replace(day=1)
        else:
            month_end = now
        count = RecognitionRecord.query.filter(
            RecognitionRecord.created_at >= month_start,
            RecognitionRecord.created_at < month_end
        ).count()
        monthly_data.append(count)

    # 最近6个月用户增长
    user_monthly = []
    for i in range(5, -1, -1):
        d = now - timedelta(days=30 * i)
        month_start = d.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        if i > 0:
            month_end = (now - timedelta(days=30 * (i - 1))).replace(day=1)
        else:
            month_end = now
        count = User.query.filter(
            User.created_at >= month_start,
            User.created_at < month_end
        ).count()
        user_monthly.append(count)

    # 作物分布
    crop_data = {}
    for r in RecognitionRecord.query.all():
        pest = r.pest_name or '未知'
        crop_data[pest] = crop_data.get(pest, 0) + 1
    top_pests = sorted(crop_data.items(), key=lambda x: x[1], reverse=True)[:10]

    return jsonify({
        'analysis_trend': {'labels': monthly_labels, 'data': monthly_data},
        'user_growth': {'labels': monthly_labels, 'data': user_monthly},
        'pest_distribution': {'labels': [p[0] for p in top_pests], 'data': [p[1] for p in top_pests]}
    })


# ---- 系统设置 ----

@app.route('/admin/settings')
@login_required
def admin_settings():
    if current_user.role != 'admin':
        flash('无权限访问。', 'danger')
        return redirect(url_for('dashboard'))
    return render_template('admin/settings.html')


@app.route('/admin/api/settings', methods=['GET'])
@login_required
def admin_api_get_settings():
    """获取所有配置"""
    if current_user.role != 'admin':
        return jsonify({'error': '无权限'}), 403
    return jsonify(load_config())


@app.route('/admin/api/settings/<section>', methods=['POST'])
@login_required
def admin_api_update_settings(section):
    """更新指定配置节"""
    if current_user.role != 'admin':
        return jsonify({'error': '无权限'}), 403
    if section not in ('model', 'system', 'alert'):
        return jsonify({'error': '无效的配置节'}), 400
    data = request.get_json(force=True)
    if not isinstance(data, dict):
        return jsonify({'error': '无效的数据格式'}), 400
    update_section(section, data)
    return jsonify({'status': 'ok', 'message': '配置已保存'})


# ============================
# 错误处理
# ============================

@app.errorhandler(404)
def not_found(e):
    return render_template('error.html', code=404, message='页面未找到'), 404


@app.errorhandler(500)
def server_error(e):
    return render_template('error.html', code=500, message='服务器内部错误'), 500


# ============================
# 主入口
# ============================

def init_database():
    """初始化数据库并创建默认管理员"""
    with app.app_context():
        db.create_all()
        # 兼容：为旧数据库添加email列（如果不存在）
        try:
            from sqlalchemy import inspect
            inspector = inspect(db.engine)
            columns = [c['name'] for c in inspector.get_columns('users')]
            if 'email' not in columns:
                db.session.execute(db.text('ALTER TABLE users ADD COLUMN email VARCHAR(100)'))
                db.session.commit()
                print("已添加email列到users表")
        except Exception:
            pass
        # 创建默认管理员
        admin = User.query.filter_by(username='admin').first()
        if not admin:
            admin = User(
                username='admin',
                nickname='管理员',
                phone='13800000000',
                role='admin'
            )
            admin.set_password('admin123')
            db.session.add(admin)
            db.session.commit()


if __name__ == '__main__':
    init_database()
    app.run(host='0.0.0.0', port=5000, debug=True)
