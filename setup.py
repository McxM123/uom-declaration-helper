from setuptools import setup, find_packages

setup(
    name="uom-auto",
    version="1.0.0",
    packages=find_packages(),
    install_requires=[
        "requests>=2.31.0",
        "Pillow>=10.0.0",
        "pycryptodome>=3.19.0",
    ],
    entry_points={
        "console_scripts": [
            "uom-script=src.script_mode:main",
            "uom-gui=src.gui:main",
        ],
    },
    python_requires=">=3.10",
)
