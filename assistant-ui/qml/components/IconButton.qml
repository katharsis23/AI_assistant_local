import QtQuick
import QtQuick.Controls
import '..'

Button {
    id: control
    property string glyph: ''
    property bool selected: false
    property bool primary: false
    readonly property real iconSize: Theme.unit * 4
    padding: Theme.gap
    spacing: Theme.unit
    hoverEnabled: true
    icon.source: glyph ? Qt.resolvedUrl('../assets/icons/' + glyph + '.svg') : ''
    icon.width: iconSize
    icon.height: iconSize
    icon.color: primary ? Theme.onAccent : selected ? Theme.accent : Theme.text
    palette.buttonText: icon.color
    background: Rectangle {
        radius: Theme.radius
        color: control.primary ? Theme.accent : control.selected || control.hovered ? Theme.raised : 'transparent'
        opacity: control.enabled ? 1 : 0.4
        Behavior on color { ColorAnimation { duration: Theme.duration } }
    }
    ToolTip.visible: hovered && text === '' && glyph !== ''
    ToolTip.text: glyph
    Accessible.name: text || glyph
}
