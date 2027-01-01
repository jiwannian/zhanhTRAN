"""Latin fonts for synthetic OCR images on Windows and Linux."""
from pathlib import Path

from PIL import ImageFont


def latin_font(size, *, serif=False):
    windows = 'times.ttf' if serif else 'arial.ttf'
    linux = 'LiberationSerif-Regular.ttf' if serif else 'LiberationSans-Regular.ttf'
    for path in (Path('C:/Windows/Fonts') / windows,
                 Path('/usr/share/fonts/truetype/liberation') / linux,
                 Path('/usr/share/fonts/truetype/liberation2') / linux):
        if path.is_file():
            return ImageFont.truetype(str(path), size)
    raise RuntimeError(f'OCR fixtures need {windows} or {linux} (Ubuntu: fonts-liberation)')
