# Product

## Smart Plug Web Monitor

### Purpose
A lightweight web application to monitor and control TP-Link Tapo P115 smart plugs using Python-kasa library, with Docker deployment on ARM-based systems.

### Target Users
- Home automation enthusiasts
- Energy monitoring users
- System administrators managing IoT devices
- Developers working with TP-Link smart devices

### Core Functionality
1. Real-time monitoring of smart plug status (power usage, voltage, current)
2. Remote control of smart plugs (turn on/off)
3. Web-based dashboard for multiple devices
4. Docker deployment for ARM architecture (Amlogic Meson GXL S905X)
5. Configuration management for multiple smart plugs

### Technology Stack
- **Backend**: Python with FastAPI (async)
- **Frontend**: HTML/CSS/JavaScript with Chart.js
- **Device Communication**: Python-kasa library
- **Containerization**: Docker with multi-stage builds
- **Architecture**: ARM/aarch64 optimized
- **Deployment**: Docker Compose

### Deployment Target
- OS: Armbian 26.8.14 bookworm aarch64
- Host: Amlogic Meson GXL (S905X) P212 Development Board
- Kernel: Linux 6.12.35-ophub
