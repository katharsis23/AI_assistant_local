pragma Singleton
import QtQuick
QtObject {
    property string active: "Mocha"
    readonly property bool light: active === "Latte"
    property var palettes: ({Mocha: {background:'#11111b',surface:'#1e1e2e',raised:'#313244',text:'#cdd6f4',muted:'#a6adc8',accent:'#cba6f7',error:'#f38ba8',success:'#a6e3a1'}, Midnight:{background:'#0b1020',surface:'#141c30',raised:'#24304b',text:'#e0e8ff',muted:'#a0afcb',accent:'#91b9ff',error:'#ff9cab',success:'#8de0b2'}, Latte:{background:'#e6e9ef',surface:'#eff1f5',raised:'#ccd0da',text:'#4c4f69',muted:'#6c6f85',accent:'#8839ef',error:'#d20f39',success:'#407a52'}})
    readonly property var p: palettes[active] || palettes.Mocha
    readonly property color background: p.background
    readonly property color surface: p.surface
    readonly property color raised: p.raised
    readonly property color text: p.text
    readonly property color muted: p.muted
    readonly property color accent: p.accent
    readonly property color error: p.error
    readonly property color success: p.success
    readonly property color onAccent: light ? '#ffffff' : '#11111b'
    readonly property real unit: metrics.height / 4
    readonly property real gap: unit * 2
    readonly property real radius: unit * 3
    readonly property int duration: 160
    property FontMetrics metrics: FontMetrics {}
}
