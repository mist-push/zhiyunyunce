"""PDF报告生成器 - 使用 ReportLab 生成真正的PDF文件"""

import os
from io import BytesIO
from datetime import datetime

from reportlab.lib.pagesizes import A4
from reportlab.lib.units import cm, mm
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.colors import HexColor, black, white, grey
from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT
from reportlab.lib import colors
from reportlab.platypus import (
    SimpleDocTemplate, Paragraph, Spacer, Image as RLImage,
    Table, TableStyle, PageBreak, KeepTogether
)
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont


def _register_font():
    """注册中文字体，优先使用系统字体"""
    font_paths = [
        r'C:\Windows\Fonts\simhei.ttf',
        r'C:\Windows\Fonts\msyh.ttc',
        r'C:\Windows\Fonts\msyhbd.ttc',
    ]
    for fp in font_paths:
        if os.path.exists(fp):
            try:
                font_name = os.path.splitext(os.path.basename(fp))[0]
                pdfmetrics.registerFont(TTFont(font_name, fp))
                return font_name
            except Exception:
                continue
    raise RuntimeError('未找到中文字体，PDF中文将无法正常显示')


FONT_NAME = _register_font()

# 颜色常量
COLOR_PRIMARY = HexColor('#198754')      # 绿色主题
COLOR_PRIMARY_DARK = HexColor('#145c32')
COLOR_DANGER = HexColor('#dc3545')
COLOR_WARNING = HexColor('#ffc107')
COLOR_INFO = HexColor('#0dcaf0')
COLOR_LIGHT_BG = HexColor('#f8f9fa')
COLOR_BORDER = HexColor('#dee2e6')

# 样式定义
def _build_styles():
    return {
        'cover_title': ParagraphStyle(
            'CoverTitle', fontName=FONT_NAME, fontSize=28,
            leading=40, alignment=TA_CENTER, textColor=white, spaceAfter=10
        ),
        'cover_subtitle': ParagraphStyle(
            'CoverSubtitle', fontName=FONT_NAME, fontSize=14,
            leading=20, alignment=TA_CENTER, textColor=HexColor('#e8f5e9'), spaceAfter=5
        ),
        'h1': ParagraphStyle(
            'H1', fontName=FONT_NAME, fontSize=20, leading=30,
            textColor=COLOR_PRIMARY, spaceAfter=10, spaceBefore=5
        ),
        'h2': ParagraphStyle(
            'H2', fontName=FONT_NAME, fontSize=14, leading=22,
            textColor=COLOR_PRIMARY_DARK, spaceAfter=6, spaceBefore=10
        ),
        'body': ParagraphStyle(
            'Body', fontName=FONT_NAME, fontSize=10.5,
            leading=18, spaceAfter=6, spaceBefore=2
        ),
        'body_bold': ParagraphStyle(
            'BodyBold', fontName=FONT_NAME, fontSize=10.5,
            leading=18, spaceAfter=6, spaceBefore=2
        ),
        'small': ParagraphStyle(
            'Small', fontName=FONT_NAME, fontSize=9,
            leading=14, textColor=HexColor('#6c757d'), spaceAfter=4
        ),
        'section_title': ParagraphStyle(
            'SectionTitle', fontName=FONT_NAME, fontSize=13,
            leading=20, textColor=COLOR_PRIMARY, spaceAfter=8,
            spaceBefore=12, borderPadding=(0, 0, 4, 0)
        ),
        'footer': ParagraphStyle(
            'Footer', fontName=FONT_NAME, fontSize=8,
            leading=10, textColor=grey, alignment=TA_CENTER
        ),
        'table_header': ParagraphStyle(
            'TableHeader', fontName=FONT_NAME, fontSize=10,
            leading=14, textColor=white, alignment=TA_CENTER
        ),
        'table_cell': ParagraphStyle(
            'TableCell', fontName=FONT_NAME, fontSize=9.5,
            leading=14, alignment=TA_LEFT
        ),
        'table_cell_center': ParagraphStyle(
            'TableCellCenter', fontName=FONT_NAME, fontSize=9.5,
            leading=14, alignment=TA_CENTER
        ),
        'label': ParagraphStyle(
            'Label', fontName=FONT_NAME, fontSize=9,
            leading=13, textColor=HexColor('#6c757d')
        ),
    }


STYLES = _build_styles()


def _make_table_style():
    return TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), COLOR_PRIMARY),
        ('TEXTCOLOR', (0, 0), (-1, 0), white),
        ('FONTNAME', (0, 0), (-1, -1), FONT_NAME),
        ('FONTSIZE', (0, 0), (-1, 0), 10),
        ('FONTSIZE', (0, 1), (-1, -1), 9.5),
        ('ALIGN', (0, 0), (-1, 0), 'CENTER'),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('TOPPADDING', (0, 0), (-1, -1), 6),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
        ('LEFTPADDING', (0, 0), (-1, -1), 8),
        ('RIGHTPADDING', (0, 0), (-1, -1), 8),
        ('GRID', (0, 0), (-1, -1), 0.5, COLOR_BORDER),
        ('ROWBACKGROUNDS', (0, 1), (-1, -1), [white, COLOR_LIGHT_BG]),
    ])


def generate_recognize_report(record, plot):
    """
    生成病虫害识别报告PDF

    Args:
        record: RecognitionRecord 对象
        plot: Plot 对象

    Returns:
        bytes: PDF 文件的二进制数据
    """
    buffer = BytesIO()
    doc = SimpleDocTemplate(
        buffer, pagesize=A4,
        leftMargin=2*cm, rightMargin=2*cm,
        topMargin=1.5*cm, bottomMargin=1.5*cm
    )

    story = []
    now = datetime.now()

    # ====== 封面页 ======
    story.extend(_build_cover(record, plot, now))
    story.append(PageBreak())

    # ====== 第二页：报告详情 ======
    story.extend(_build_page_header(record, now))
    story.append(Spacer(1, 0.4*cm))

    # 1. 识别结果概要
    story.extend(_build_section_header('一、识别结果'))
    story.extend(_build_result_summary(record))
    story.append(Spacer(1, 0.3*cm))

    # 2. 症状描述
    story.extend(_build_section_header('二、症状描述'))
    story.append(Paragraph(record.symptoms or '无描述', STYLES['body']))
    story.append(Spacer(1, 0.3*cm))

    # 3. 防治建议
    story.extend(_build_section_header('三、防治建议'))
    treatment = record.treatment or '暂无防治建议'
    # 换行符替换为ReportLab可识别的换行
    treatment_html = treatment.replace('\n', '<br/>')
    story.append(Paragraph(treatment_html, STYLES['body']))
    story.append(Spacer(1, 0.3*cm))

    # 4. 预防措施
    story.extend(_build_section_header('四、预防措施'))
    story.append(Paragraph(record.prevention or '暂无预防措施', STYLES['body']))
    story.append(Spacer(1, 0.3*cm))

    # 5. 地块信息
    if plot:
        story.extend(_build_section_header('五、地块信息'))
        story.extend(_build_plot_info(plot))
        story.append(Spacer(1, 0.3*cm))

    # 6. 复查建议
    story.extend(_build_section_header('六、复查建议'))
    if record.review_interval:
        story.append(Paragraph(
            f'建议每隔 <b>{record.review_interval}</b> 天复查一次，密切观察病虫害发展情况。',
            STYLES['body']
        ))
    else:
        story.append(Paragraph(
            '请根据实际情况定期复查，建议每5-7天巡查一次。',
            STYLES['body']
        ))

    # 7. 图片
    if record.image_path:
        story.append(Spacer(1, 0.5*cm))
        story.extend(_build_section_header('附：识别图片'))
        image_path = os.path.join(os.path.dirname(__file__), 'static', record.image_path)
        if os.path.exists(image_path):
            try:
                img = RLImage(image_path, width=12*cm, height=9*cm, kind='proportional')
                story.append(img)
            except Exception:
                story.append(Paragraph('（图片加载失败）', STYLES['small']))

    # 页脚
    story.append(Spacer(1, 1*cm))
    story.append(Paragraph(
        f'— 报告由智耘云策系统自动生成 | {now.strftime("%Y-%m-%d %H:%M")} —',
        STYLES['footer']
    ))

    doc.build(story)
    buffer.seek(0)
    return buffer.getvalue()


def _build_cover(record, plot, now):
    """封面页"""
    elements = []
    elements.append(Spacer(1, 4*cm))

    # 顶部装饰色块
    cover_table_data = [['']]
    cover_table = Table(cover_table_data, colWidths=[16*cm], rowHeights=[2*cm])
    cover_table.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, -1), COLOR_PRIMARY),
        ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
    ]))
    elements.append(cover_table)
    elements.append(Spacer(1, 0.8*cm))

    # 标题
    elements.append(Paragraph('病虫害识别报告', STYLES['cover_title']))
    elements.append(Spacer(1, 0.3*cm))
    elements.append(Paragraph(
        f'病虫害名称：{record.pest_name}',
        ParagraphStyle('CoverPest', fontName=FONT_NAME, fontSize=16,
                       leading=24, alignment=TA_CENTER, textColor=COLOR_PRIMARY,
                       spaceAfter=20)
    ))
    elements.append(Spacer(1, 0.5*cm))

    # 信息卡片背景
    info_data = []
    info_items = [
        ('报告编号', f'REC-{record.id:05d}'),
        ('识别时间', record.created_at.strftime('%Y-%m-%d %H:%M')),
        ('作物类型', plot.crop_type if plot else '--'),
        ('生长阶段', plot.growth_stage if plot else '--'),
        ('识别置信度', f'{record.confidence * 100:.1f}%'),
        ('生成时间', now.strftime('%Y-%m-%d %H:%M')),
    ]
    for label, value in info_items:
        info_data.append([
            Paragraph(f'<b>{label}</b>', STYLES['label']),
            Paragraph(value, STYLES['body'])
        ])

    info_table = Table(info_data, colWidths=[5*cm, 11*cm])
    info_table.setStyle(TableStyle([
        ('FONTNAME', (0, 0), (-1, -1), FONT_NAME),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('TOPPADDING', (0, 0), (-1, -1), 5),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 5),
        ('LEFTPADDING', (0, 0), (-1, 0), 12),
        ('RIGHTPADDING', (0, 0), (-1, -1), 12),
        ('LINEBELOW', (0, 0), (-1, -1), 0.3, COLOR_BORDER),
        ('LINEBELOW', (0, -1), (-1, -1), 0, COLOR_BORDER),
        ('BACKGROUND', (0, 0), (0, -1), COLOR_LIGHT_BG),
    ]))
    elements.append(info_table)
    elements.append(Spacer(1, 2*cm))

    # 底部说明
    elements.append(Paragraph(
        '<i>本报告由人工智能识别系统自动生成，仅供农业管理参考。</i>',
        ParagraphStyle('Disclaimer', fontName=FONT_NAME, fontSize=9,
                       leading=14, alignment=TA_CENTER, textColor=grey)
    ))

    return elements


def _build_page_header(record, now):
    """页眉"""
    elements = []
    header_data = [[
        Paragraph(f'病虫害识别报告', STYLES['h1']),
        Paragraph(f'编号：REC-{record.id:05d}', ParagraphStyle(
            'HeaderRight', fontName=FONT_NAME, fontSize=9,
            leading=14, alignment=TA_RIGHT, textColor=grey
        ))
    ]]
    header_table = Table(header_data, colWidths=[10*cm, 6*cm])
    header_table.setStyle(TableStyle([
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ('LINEBELOW', (0, 0), (-1, 0), 1, COLOR_PRIMARY),
    ]))
    elements.append(header_table)
    return elements


def _build_section_header(title):
    """段落标题"""
    return [Paragraph(title, STYLES['section_title'])]


def _build_result_summary(record):
    """识别结果概要"""
    data = [
        [Paragraph('项目', STYLES['table_header']),
         Paragraph('结果', STYLES['table_header'])],
        [Paragraph('病虫害名称', STYLES['table_cell']),
         Paragraph(f'<b>{record.pest_name}</b>', STYLES['table_cell'])],
        [Paragraph('识别置信度', STYLES['table_cell']),
         Paragraph(f'{record.confidence * 100:.1f}%', STYLES['table_cell_center'])],
        [Paragraph('是否需要审核', STYLES['table_cell']),
         Paragraph(
             '<font color="red">是</font>' if record.needs_review else '<font color="green">否</font>',
             STYLES['table_cell_center']
         )],
        [Paragraph('审核状态', STYLES['table_cell']),
         Paragraph('已审核' if record.reviewed else '未审核', STYLES['table_cell_center'])],
    ]
    t = Table(data, colWidths=[4*cm, 8*cm])
    t.setStyle(_make_table_style())
    return [t]


def _build_plot_info(plot):
    """地块信息"""
    data = [
        [Paragraph('项目', STYLES['table_header']),
         Paragraph('信息', STYLES['table_header'])],
        [Paragraph('地块名称', STYLES['table_cell']),
         Paragraph(plot.name, STYLES['table_cell'])],
        [Paragraph('作物类型', STYLES['table_cell']),
         Paragraph(plot.crop_type, STYLES['table_cell'])],
        [Paragraph('面积', STYLES['table_cell']),
         Paragraph(f'{plot.area} 亩', STYLES['table_cell_center'])],
        [Paragraph('生长阶段', STYLES['table_cell']),
         Paragraph(plot.growth_stage or '--', STYLES['table_cell'])],
        [Paragraph('位置', STYLES['table_cell']),
         Paragraph(plot.location or '--', STYLES['table_cell'])],
    ]
    t = Table(data, colWidths=[4*cm, 8*cm])
    t.setStyle(_make_table_style())
    return [t]
