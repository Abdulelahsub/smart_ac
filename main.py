"""Application entry point."""

from app_gui import FBDApp


def main() -> None:
    app = FBDApp()
    app.mainloop()


if __name__ == "__main__":
    main()
