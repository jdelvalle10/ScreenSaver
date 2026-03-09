# ScreenSaver (Terminal, Python)

A four-quadrant terminal screensaver for Ubuntu/Linux:

1. **Upper-left**: Local IP + simulated remote IP with octet bar chart.
2. **Upper-right**: Random filenames scrolling with random speeds/colors.
3. **Lower-left**: Zodiac/Matrix-like symbol rain animation.
4. **Lower-right**: Dynamic bouncing pentagon rendered with **pygame** and displayed as ASCII.

## Requirements

- Python 3.10+
- `pygame`

Install dependency:

```bash
pip install pygame
```

## Run

```bash
python3 screensaver.py
```

- Exit with `Ctrl+C` (or press `q`).
- Best experience in a large terminal window.
