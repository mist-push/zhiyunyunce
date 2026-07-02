"""数据库模型定义"""
import datetime as dt
from flask_sqlalchemy import SQLAlchemy
from flask_login import UserMixin
from werkzeug.security import generate_password_hash, check_password_hash

db = SQLAlchemy()


def beijing_now():
    """返回北京时间 (UTC+8)"""
    return dt.datetime.utcnow() + dt.timedelta(hours=8)


class User(UserMixin, db.Model):
    """用户模型"""
    __tablename__ = 'users'
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(50), unique=True, nullable=False)
    password_hash = db.Column(db.String(256), nullable=False)
    nickname = db.Column(db.String(50), nullable=False)
    email = db.Column(db.String(100), nullable=True)
    phone = db.Column(db.String(20))
    role = db.Column(db.String(20), default='farmer')  # farmer, admin
    is_active_account = db.Column(db.Boolean, default=True)
    created_at = db.Column(db.DateTime, default=beijing_now)
    # 关联
    plots = db.relationship('Plot', backref='owner', lazy=True, cascade='all, delete-orphan')
    recognition_records = db.relationship('RecognitionRecord', backref='user', lazy=True, cascade='all, delete-orphan')
    farm_records = db.relationship('FarmRecord', backref='user', lazy=True, cascade='all, delete-orphan')
    
    def set_password(self, password):
        self.password_hash = generate_password_hash(password)
    
    def check_password(self, password):
        return check_password_hash(self.password_hash, password)


class Plot(db.Model):
    """地块模型"""
    __tablename__ = 'plots'
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    name = db.Column(db.String(100), nullable=False)
    crop_type = db.Column(db.String(50), nullable=False)  # 作物种类
    area = db.Column(db.Float, nullable=False)  # 面积（亩）
    location = db.Column(db.String(200))  # 位置描述
    growth_stage = db.Column(db.String(50), default='播种期')  # 生长阶段
    created_at = db.Column(db.DateTime, default=beijing_now)
    updated_at = db.Column(db.DateTime, default=beijing_now, onupdate=beijing_now)
    # 关联
    recognition_records = db.relationship('RecognitionRecord', backref='plot', lazy=True, cascade='all, delete-orphan')
    farm_records = db.relationship('FarmRecord', backref='plot', lazy=True, cascade='all, delete-orphan')


class RecognitionRecord(db.Model):
    """病虫害识别记录模型"""
    __tablename__ = 'recognition_records'
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    plot_id = db.Column(db.Integer, db.ForeignKey('plots.id'), nullable=False)
    image_path = db.Column(db.String(300))
    pest_name = db.Column(db.String(100))  # 识别出的病虫害名称
    confidence = db.Column(db.Float)  # 置信度
    symptoms = db.Column(db.Text)  # 症状描述
    treatment = db.Column(db.Text)  # 防治建议
    prevention = db.Column(db.Text)  # 预防措施
    review_interval = db.Column(db.String(100))  # 复查建议
    needs_review = db.Column(db.Boolean, default=False)  # 是否需要人工复核
    reviewed = db.Column(db.Boolean, default=False)  # 是否已复核
    notes = db.Column(db.Text)  # 用户备注
    created_at = db.Column(db.DateTime, default=beijing_now)


class FarmRecord(db.Model):
    """农事记录模型"""
    __tablename__ = 'farm_records'
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    plot_id = db.Column(db.Integer, db.ForeignKey('plots.id'), nullable=False)
    record_type = db.Column(db.String(50), nullable=False)  # 施肥、灌溉、打药、采收、巡田、其他
    description = db.Column(db.Text)
    amount = db.Column(db.String(100))  # 用量
    notes = db.Column(db.Text)  # 备注
    created_at = db.Column(db.DateTime, default=beijing_now)


class Alert(db.Model):
    """预警模型"""
    __tablename__ = 'alerts'
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    plot_id = db.Column(db.Integer, db.ForeignKey('plots.id'), nullable=True)
    alert_type = db.Column(db.String(50), nullable=False)  # weather, pest, growth
    title = db.Column(db.String(200), nullable=False)
    content = db.Column(db.Text)
    level = db.Column(db.String(20), default='info')  # info, warning, danger
    is_read = db.Column(db.Boolean, default=False)
    created_at = db.Column(db.DateTime, default=beijing_now)
