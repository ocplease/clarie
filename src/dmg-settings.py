# dmgbuild settings for Clarie.dmg (package.sh passes app, background and icon with -D).
# Icon positions must match the layout drawn by src/dmg-background.swift.
import os.path

app = defines["app"]
files = [app]
symlinks = {"Applications": "/Applications"}
icon = defines["icon"]                      # the mounted disk's icon in Finder and on the desktop
background = defines["background"]          # .tiff holding the 1x and 2x pictures

format = "ULMO"
filesystem = "HFS+"
size = None

default_view = "icon-view"
show_status_bar = show_tab_view = show_toolbar = show_pathbar = show_sidebar = False
window_rect = ((200, 360), (660, 420))   # (x, y from the bottom of the screen), (width, height)
icon_size = 112
text_size = 13
arrange_by = None
icon_locations = {os.path.basename(app): (180, 210), "Applications": (480, 210)}
hide_extensions = [os.path.basename(app)]
