---
version: alpha
name: VPS Cluster — Google Material 3 & AI Identity
description: Authentic Google Cloud Console × Google AI Studio × Material Design 3 design system with light-first tonal surfaces, adaptive Google Dark mode, single dominant Google Blue accent, and restrained Google AI four-color energy highlights.
colors:
  light:
    canvas: "#f0f4f9"
    surface: "#ffffff"
    surface-container-low: "#f8fafd"
    surface-container: "#f0f4f9"
    surface-container-high: "#e9eef6"
    outline: "#dde3ea"
    outline-strong: "#c4c7c5"
    on-surface: "#1f1f1f"
    on-surface-variant: "#444746"
    on-surface-muted: "#5f6368"
    primary: "#1a73e8"
    primary-hover: "#1557b0"
    primary-container: "#d3e3fd"
    on-primary-container: "#041e49"
    green: "#137333"
    green-container: "#e6f4ea"
    amber: "#b06000"
    amber-container: "#fef7e0"
    red: "#c5221f"
    red-container: "#fce8e6"
    purple: "#7627bb"
    purple-container: "#f3e8fd"
  dark:
    canvas: "#131314"
    surface: "#1e1f20"
    surface-container-low: "#1b1c1d"
    surface-container: "#282a2c"
    surface-container-high: "#333537"
    outline: "#3c4043"
    outline-strong: "#5f6368"
    on-surface: "#e3e3e3"
    on-surface-variant: "#c4c7c5"
    on-surface-muted: "#9aa0a6"
    primary: "#8ab4f8"
    primary-hover: "#aecbfa"
    primary-container: "#004a77"
    on-primary-container: "#c2e7ff"
    green: "#81c995"
    green-container: "rgba(129, 201, 149, 0.16)"
    amber: "#fdd663"
    amber-container: "rgba(253, 214, 99, 0.16)"
    red: "#f28b82"
    red-container: "rgba(242, 139, 130, 0.16)"
    purple: "#d7aefb"
    purple-container: "rgba(215, 174, 251, 0.16)"
  brand-energy:
    blue: "#4285f4"
    violet: "#9b72cb"
    red: "#ea4335"
    yellow: "#fbbc04"
    green: "#34a853"
typography:
  display-kpi:
    fontFamily: "Google Sans, Product Sans, Inter, PingFang SC, Microsoft YaHei, sans-serif"
    fontSize: 28px
    fontWeight: 500
    lineHeight: 1.2
    letterSpacing: -0.02em
    fontFeature: '"tnum" 1'
  headline-section:
    fontFamily: "Google Sans, Inter, PingFang SC, Microsoft YaHei, sans-serif"
    fontSize: 20px
    fontWeight: 500
    lineHeight: 1.3
    letterSpacing: -0.015em
  body-md:
    fontFamily: "Google Sans Text, Inter, Roboto, PingFang SC, Microsoft YaHei, sans-serif"
    fontSize: 14px
    fontWeight: 400
    lineHeight: 1.5
  label-sm:
    fontFamily: "Google Sans Text, Inter, Roboto, sans-serif"
    fontSize: 12px
    fontWeight: 500
    lineHeight: 1.35
rounded:
  sm: 8px
  md: 12px
  lg: 20px
  xl: 28px
  pill: 9999px
spacing:
  unit: 8px
  sidebar-width: 256px
  topbar-height: 64px
  card-gap: 16px
  section-gap: 32px
motion:
  standard:
    duration: 200ms
    timingFunction: "cubic-bezier(0.2, 0, 0, 1)"
  emphasized:
    duration: 280ms
    timingFunction: "cubic-bezier(0.2, 0, 0, 1)"
---

# VPS Cluster — Google Material 3 Design System (`DESIGN.md`)

## Core Philosophy
Built around Google's contemporary **Material Design 3** and **AI-Era Visual Identity** ("Content is always king" + dominant single hue + restrained energy cues):
- **Light-First Tonal Clarity + Adaptive Google Dark Mode**: Soft `#f0f4f9` Google Workspace canvas with crisp `#ffffff` `20px` cards in Light mode; Gemini/AI Studio `#131314` / `#1e1f20` charcoal surfaces in Dark mode, switchable in one click (`localStorage["vps_theme"]`).
- **Workspace Navigation Architecture**: Persistent `256px` left Navigation Drawer with pill active indicators (`#d3e3fd` / `#004a77`) + clean `64px` top App Bar; gracefully collapses to a slide-over drawer on mobile (`<= 1024px`).
- **Single Dominant Hue + Energy Accents**: Google Blue (`#1a73e8` / `#8ab4f8`) anchors all primary actions; Google's hue-shifted four-color energy gradient appears strictly on the geometric brand mark, top sync progress hairline, active benchmark indicator, and #1 Podium ribbon.
- **Zero-CDN Self-Hosted**: Uses system geometric sans + clean inline Material-style SVG icons, native Canvas charts that adapt dynamically to light/dark themes, and Cloud Shell–style dark WebSSH terminal inside Material 3 modal chrome.
