from setuptools import find_namespace_packages, setup

setup(
    name="cli-anything-platform",
    version="1.0.0",
    description="CLI harness for the platform test platform (requirements, cases, defects, execution, quality).",
    long_description=open("cli_anything/platform/README.md", encoding="utf-8").read(),
    long_description_content_type="text/markdown",
    author="platform",
    license="MIT",
    python_requires=">=3.10",
    packages=find_namespace_packages(include=["cli_anything.*"]),
    include_package_data=True,
    package_data={
        "cli_anything.platform": ["README.md", "skills/*.md"],
    },
    install_requires=["click>=8.0"],
    extras_require={"repl": ["prompt-toolkit>=3.0"]},
    entry_points={
        "console_scripts": [
            "cli-anything-platform=cli_anything.platform.platform_cli:cli",
        ]
    },
    classifiers=[
        "Environment :: Console",
        "Programming Language :: Python :: 3",
        "Programming Language :: Python :: 3.10",
        "Topic :: Software Development :: Testing",
    ],
)
