"""JMI Installer — independent installer/upgrader/uninstaller for the AI Job Market Intelligence Django project
and the JMI Control Board. It never imports either project; it installs their wheels from an offline payload
and interacts with them only through the runtime contract (config.toml, install.json, subprocess commands)."""
__version__ = "1.0.0"
