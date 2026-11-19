"""生成示例知识库中的 DOCX 与 PDF 文档。

Markdown/TXT 示例直接以文本维护；DOCX/PDF 由本脚本生成，便于复现。
运行：
    python scripts/build_example_docs.py
"""

from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
EXAMPLES_DIR = PROJECT_ROOT / "examples" / "knowledge_base"

OFFBOARDING_SECTIONS: list[tuple[str, list[str]]] = [
    (
        "一、离职前准备",
        [
            "员工提交离职申请后，HR 在人事系统发起离职流程，IT 在 1 个工作日内收到账号回收任务。",
            "直属主管确认工作交接人、文件移交目录和需要保留的业务数据。",
            "离职员工应整理个人工作文件，移交到部门共享目录或项目空间，不要保留在个人电脑桌面。",
            "涉及客户数据、财务资料的岗位，需由数据所有者确认移交清单。",
        ],
    ),
    (
        "二、账号与权限回收",
        [
            "离职最后工作日 18:00 起，域账号、邮箱、VPN、企业微信和业务系统权限统一停用。",
            "邮箱保留 30 天只读访问权限，仅限直属主管申请后由 IT 导出必要邮件。",
            "企业网盘个人空间保留 30 天，部门空间文件不受影响。",
            "代码仓库、服务器和数据库账号由系统负责人同步回收。",
            "所有权限回收操作写入审计日志，HR 可在流程中查看进度。",
        ],
    ),
    (
        "三、设备归还",
        [
            "归还设备包括笔记本、电源适配器、扩展坞、外接显示器、键鼠、工牌和硬件令牌。",
            "IT 现场核对资产编号与配件清单，检查设备外观、屏幕和接口是否完好。",
            "设备存在人为损坏或丢失时，按资产管理制度评估赔偿。",
            "归还前员工应退出所有账号，删除个人文件；IT 会在验收后统一重装系统。",
            "个人设备需移除 MDM 配置和企业应用，由 IT 确认企业数据已清除。",
        ],
    ),
    (
        "四、数据与文件处理",
        [
            "公司数据不得复制、带走或上传到个人网盘。",
            "个人空间中的工作文件应在离职前移交，超过保留期后由 IT 按策略清理。",
            "涉密文件按密级要求移交或销毁，并保留销毁记录。",
            "离职员工不得保留客户名单、合同、源代码和财务数据。",
        ],
    ),
    (
        "五、异常情况",
        [
            "设备丢失：立即联系服务台和安全团队，按设备丢失流程处理。",
            "账号无法登录但仍在职：由 HR 确认离职流程状态后，IT 恢复临时访问。",
            "远程办公员工：可通过快递归还设备，需使用可追踪物流并购买保价。",
            "未归还设备：HR 可暂停离职证明办理，直至资产结清。",
        ],
    ),
    (
        "六、服务台联系方式",
        [
            "服务台电话：4000 转 1",
            "服务邮箱：servicedesk@example.com",
            "办公时间：工作日 9:00-18:00",
        ],
    ),
]

ASSET_SECTIONS: list[tuple[str, list[str]]] = [
    (
        "一、适用范围",
        [
            "本流程适用于公司配发的笔记本、台式机、显示器、扩展坞、打印机和移动设备。",
            "员工应爱护公司资产，不得擅自拆机、改装或转借他人。",
        ],
    ),
    (
        "二、报修流程",
        [
            "在 IT 服务台选择“资产报修”模板，填写资产编号、设备型号、故障现象和影响程度。",
            "服务台先进行远程诊断，能远程解决的当场处理。",
            "需要现场处理的，按紧急程度安排工程师上门或送修。",
            "维修期间可申请备用机，备用机需在设备修复后 3 个工作日内归还。",
            "维修完成后员工验收并签字，工单关闭。",
        ],
    ),
    (
        "三、响应时效",
        [
            "一般故障：4 小时内响应，1 个工作日内处理。",
            "影响会议或关键业务的故障：30 分钟内响应。",
            "需要厂商维修的：3 个工作日内给出预计完成时间。",
        ],
    ),
    (
        "四、借用与归还",
        [
            "临时借用设备需填写借用单，注明用途和归还日期。",
            "借用设备不得转借、带离办公区或用于与工作无关的用途。",
            "逾期未归还时，服务台会通知直属主管催还。",
        ],
    ),
    (
        "五、费用与责任",
        [
            "正常使用造成的故障由公司承担维修费用。",
            "人为损坏、进水、摔落或丢失，按资产折旧和维修报价评估责任。",
            "超过保修期的设备，由 IT 评估维修或更换。",
        ],
    ),
]


def _build_docx(path: Path) -> None:
    from docx import Document

    document = Document()
    document.add_heading("离职人员设备归还与账号回收流程", level=0)
    document.add_paragraph("文档编号：KB-1024    版本：1.2    适用部门：全体员工")
    document.add_paragraph(
        "本文说明员工离职时的账号停用、权限回收、设备归还与数据交接要求。"
        "所有流程均需在 HR 离职流程中留痕。"
    )
    for heading, paragraphs in OFFBOARDING_SECTIONS:
        document.add_heading(heading, level=1)
        for paragraph in paragraphs:
            document.add_paragraph(paragraph)
    document.save(path)


def _build_pdf(path: Path) -> None:
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.cidfonts import UnicodeCIDFont
    from reportlab.pdfgen import canvas

    pdfmetrics.registerFont(UnicodeCIDFont("STSong-Light"))
    pdf = canvas.Canvas(str(path), pagesize=A4)
    _width, height = A4
    left = 20 * mm
    top = height - 22 * mm
    line_height = 6.5 * mm

    def new_page() -> float:
        pdf.setFont("STSong-Light", 16)
        pdf.drawString(left, top, "IT 资产报修、借用与归还流程")
        pdf.setFont("STSong-Light", 9)
        pdf.drawString(left, top - 7 * mm, "文档编号：KB-1028    版本：1.0")
        return top - 18 * mm

    def write_line(text: str, y: float) -> float:
        if y < 20 * mm:
            pdf.showPage()
            y = new_page()
        pdf.setFont("STSong-Light", 10.5)
        pdf.drawString(left, y, text)
        return y - line_height

    y = new_page()
    for heading, paragraphs in ASSET_SECTIONS:
        if y < 30 * mm:
            pdf.showPage()
            y = new_page()
        pdf.setFont("STSong-Light", 12)
        pdf.drawString(left, y, heading)
        y -= line_height
        for paragraph in paragraphs:
            # 简单按字符宽度折行，中文文档每行约 40 字
            line = ""
            for char in paragraph:
                if len(line) >= 40:
                    y = write_line(line, y)
                    line = ""
                line += char
            if line:
                y = write_line(line, y)
        y -= 3 * mm
    pdf.save()


def main() -> int:
    EXAMPLES_DIR.mkdir(parents=True, exist_ok=True)
    _build_docx(EXAMPLES_DIR / "offboarding-it.docx")
    _build_pdf(EXAMPLES_DIR / "asset-repair.pdf")
    print("已生成：offboarding-it.docx, asset-repair.pdf")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
