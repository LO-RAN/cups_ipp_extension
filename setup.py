from setuptools import find_packages, setup

setup(
    name="cups_ipp",
    version="0.0.27",
    description="Dynatrace remote extension monitoring CUPS print servers (Solaris) via IPP",
    packages=find_packages(exclude=["tests"]),
    python_requires=">=3.10",
    install_requires=["dt-extensions-sdk"],
    extras_require={"dev": ["dt-extensions-sdk[cli]"]},
    entry_points={"console_scripts": ["cups_ipp=cups_ipp.__main__:main"]},
)
