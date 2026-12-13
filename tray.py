"""System tray icon so the tracker can live in the background."""
import pystray
from PIL import Image, ImageDraw


def start_tray(actions):
    """Start the tray icon on its own thread; menu clicks are posted to the `actions` queue."""
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    draw.ellipse((4, 4, 60, 60), fill=(76, 175, 80))
    draw.ellipse((20, 20, 44, 44), fill=(30, 30, 36))

    def post(action):
        return lambda icon, item: actions.put(action)

    menu = pystray.Menu(
        pystray.MenuItem("Show / hide widget", post("toggle"), default=True),
        pystray.MenuItem("Start / stop focus session", post("focus")),
        pystray.MenuItem("Add task", post("task")),
        pystray.MenuItem("Set today's goal", post("goal")),
        pystray.MenuItem("Productivity ideas", post("ideas")),
        pystray.MenuItem("Pause / resume tracking", post("pause")),
        pystray.MenuItem("Today's graph", post("report")),
        pystray.MenuItem("Camera check on / off", post("camera")),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Quit tracker", post("quit")),
    )
    icon = pystray.Icon("ProductivityTracker", img, "Productivity Tracker", menu)
    icon.run_detached()
    return icon
