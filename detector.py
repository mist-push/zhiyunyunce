"""AI病虫害识别模块 - 使用YOLOv8分类模型进行真实图像识别"""
import os
from pathlib import Path
from ultralytics import YOLO


# PlantVillage 38类 → 中文名
PLANTVILLAGE_NAMES_CN = {
    'Apple___Apple_scab': '苹果黑星病',
    'Apple___Black_rot': '苹果黑腐病',
    'Apple___Cedar_apple_rust': '苹果雪松锈病',
    'Apple___healthy': '苹果叶片(健康)',
    'Blueberry___healthy': '蓝莓叶片(健康)',
    'Cherry_(including_sour)___Powdery_mildew': '樱桃白粉病',
    'Cherry_(including_sour)___healthy': '樱桃叶片(健康)',
    'Corn_(maize)___Cercospora_leaf_spot Gray_leaf_spot': '玉米灰斑病',
    'Corn_(maize)___Common_rust_': '玉米锈病',
    'Corn_(maize)___Northern_Leaf_Blight': '玉米大斑病',
    'Corn_(maize)___healthy': '玉米叶片(健康)',
    'Grape___Black_rot': '葡萄黑腐病',
    'Grape___Esca_(Black_Measles)': '葡萄黑麻疹病',
    'Grape___Leaf_blight_(Isariopsis_Leaf_Spot)': '葡萄叶枯病',
    'Grape___healthy': '葡萄叶片(健康)',
    'Orange___Haunglongbing_(Citrus_greening)': '柑橘黄龙病',
    'Peach___Bacterial_spot': '桃细菌性斑点病',
    'Peach___healthy': '桃叶片(健康)',
    'Pepper,_bell___Bacterial_spot': '甜椒细菌性斑点病',
    'Pepper,_bell___healthy': '甜椒叶片(健康)',
    'Potato___Early_blight': '马铃薯早疫病',
    'Potato___Late_blight': '马铃薯晚疫病',
    'Potato___healthy': '马铃薯叶片(健康)',
    'Raspberry___healthy': '覆盆子叶片(健康)',
    'Soybean___healthy': '大豆叶片(健康)',
    'Squash___Powdery_mildew': '南瓜白粉病',
    'Strawberry___Leaf_scorch': '草莓叶枯病',
    'Strawberry___healthy': '草莓叶片(健康)',
    'Tomato___Bacterial_spot': '番茄细菌性斑点病',
    'Tomato___Early_blight': '番茄早疫病',
    'Tomato___Late_blight': '番茄晚疫病',
    'Tomato___Leaf_Mold': '番茄叶霉病',
    'Tomato___Septoria_leaf_spot': '番茄叶斑病',
    'Tomato___Spider_mites Two-spotted_spider_mite': '番茄红蜘蛛',
    'Tomato___Target_Spot': '番茄靶斑病',
    'Tomato___Tomato_Yellow_Leaf_Curl_Virus': '番茄黄化卷叶病毒',
    'Tomato___Tomato_mosaic_virus': '番茄花叶病毒',
    'Tomato___healthy': '番茄叶片(健康)',
}


def to_chinese_name(english_name):
    """将PlantVillage英文类名转为中文名"""
    return PLANTVILLAGE_NAMES_CN.get(english_name, english_name)


# 全局单例
_model = None


def get_model(model_path=None):
    """获取YOLO分类模型（单例加载）"""
    global _model
    if _model is None:
        path = model_path or os.environ.get(
            'YOLO_MODEL_PATH',
            str(Path(__file__).parent / 'models' / 'best.pt')
        )
        if not os.path.exists(path):
            raise FileNotFoundError(
                f"模型文件不存在: {path}\n"
                f"请将训练好的YOLO模型放到 models/best.pt"
            )
        _model = YOLO(path)
    return _model


def detect_pest(image_path, model_path=None, conf_threshold=0.25):
    """
    对图片进行病虫害识别（分类模式，78fps）

    返回:
        dict: {
            "detected": bool,
            "pest_name": str,       # 中文名
            "pest_name_en": str,    # 英文名（用于查知识库）
            "confidence": float,
            "all_detections": list,
            "count": int
        }
    """
    model = get_model(model_path)
    results = model(image_path)

    detections = []
    for result in results:
        probs = result.probs
        if probs is None:
            continue

        # 提取 top-5 预测
        top5_indices = probs.top5
        top5_confs = probs.top5conf

        for i, cls_id in enumerate(top5_indices):
            conf = float(top5_confs[i].cpu().numpy())
            class_name_en = model.names.get(int(cls_id), f"class_{cls_id}")
            class_name_cn = to_chinese_name(class_name_en)
            detections.append({
                "class_name": class_name_cn,
                "class_name_en": class_name_en,
                "confidence": round(conf, 4),
            })

        # 只取置信度高于阈值的
        detections = [d for d in detections if d["confidence"] >= conf_threshold]

    top = detections[0] if detections else None
    return {
        "detected": len(detections) > 0,
        "pest_name": top["class_name"] if top else "未识别到病虫害",
        "pest_name_en": top["class_name_en"] if top else "",
        "confidence": top["confidence"] if top else 0.0,
        "all_detections": detections,
        "count": len(detections),
    }
