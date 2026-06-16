import sys
import argparse


def main():
    parser = argparse.ArgumentParser(description="UoM 快速申报自动化系统")
    parser.add_argument("--script", action="store_true", help="启用无界面脚本模式")
    parser.add_argument("--user-index", type=int, default=None, help="脚本模式：用户索引")
    parser.add_argument("--date", type=str, default=None, help="脚本模式：预约日期")
    parser.add_argument("--time", type=str, default=None, help="脚本模式：开始时间")
    args = parser.parse_args()

    if args.script:
        from src.script_mode import run_script
        sys.exit(run_script(args))
    else:
        from src.gui import main as gui_main
        gui_main()


if __name__ == "__main__":
    main()
