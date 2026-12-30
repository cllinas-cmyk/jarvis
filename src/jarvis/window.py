"""Jarvis's window: its screen, without a web browser around it."""
import sys

import webview


def main() -> None:
    webview.create_window("Jarvis", sys.argv[1], width=1440, height=920, min_size=(420, 600), background_color="#070d14",
                          text_select=True)  # without this a Mac window won't let you select or write in a page
    webview.start()


if __name__ == "__main__":
    main()
