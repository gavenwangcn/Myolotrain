"""
Pillow 10+ 兼容补丁：FreeTypeFont.getsize 已删除，YOLOv5 plots.py 仍在调用。
用 getbbox 补回 (width, height)。
"""
import logging

logger = logging.getLogger(__name__)


def apply_patch() -> None:
    try:
        from PIL import ImageFont
    except ImportError:
        logger.warning("Pillow is not installed; font size compat patch skipped")
        return

    font_cls = getattr(ImageFont, "FreeTypeFont", None)
    if font_cls is None or hasattr(font_cls, "getsize"):
        return

    def getsize(self, text, *args, **kwargs):
        left, top, right, bottom = self.getbbox(text)
        return right - left, bottom - top

    font_cls.getsize = getsize
    logger.info("Applied Pillow compat patch: FreeTypeFont.getsize -> getbbox")
