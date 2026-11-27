from setuptools import setup, find_packages

setup(
    name="teg",
    version="0.1.0",
    packages=find_packages(),
    package_data={"teg": ["cloud-init/*"]},
    include_package_data=True,
    install_requires=[
        "libvirt-python>=10.7.0",
        "lxml>=5.3.0",
    ],
    entry_points={
        'console_scripts': [
            'teg=teg.cli:main',
        ],
    },
    description="A tool for managing VMs and networks",
    license="MIT",
    keywords="virtualization, libvirt, qemu",
    python_requires=">=3.6",
)
