import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import '..'
ColumnLayout {
    required property var host
    Label { text: 'APPEARANCE'; color: Theme.accent; font.bold: true }
    Repeater { model: Object.keys(Theme.palettes); delegate: RadioButton { required property string modelData; text: modelData; checked: Theme.active === modelData; onClicked: Theme.active = modelData } }
    Label { text: 'BACKEND'; color: Theme.accent; font.bold: true }
    Label { Layout.fillWidth: true; text: host.connected ? 'Connected' : 'Offline'; color: Theme.muted }
    Label { Layout.fillWidth: true; text: 'Transport: local Unix socket (production)'; wrapMode: Text.Wrap; color: Theme.muted }
    Item { Layout.fillHeight: true }
}
