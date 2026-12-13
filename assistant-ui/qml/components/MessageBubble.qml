import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import '..'
Item {
    id: bubble
    property var message
    readonly property bool user: message.role === 'user'
    implicitHeight: card.implicitHeight
    Rectangle {
        id: card
        width: parent.width * 0.94
        anchors.right: bubble.user ? parent.right : undefined
        anchors.left: bubble.user ? undefined : parent.left
        implicitHeight: body.implicitHeight + Theme.gap * 2
        height: implicitHeight
        radius: Theme.radius
        color: bubble.user ? Theme.raised : Theme.surface
        ColumnLayout {
            id: body
            anchors.left: parent.left; anchors.right: parent.right; anchors.top: parent.top
            anchors.margins: Theme.gap
            spacing: Theme.unit
            Label { text: bubble.user ? 'YOU' : (bubble.message.role || 'assistant').toUpperCase(); color: Theme.accent; font.bold: true }
            Repeater {
                model: String(bubble.message.content ?? bubble.message.text ?? '').split(/```/)
                delegate: ColumnLayout {
                    required property string modelData
                    required property int index
                    Layout.fillWidth: true
                    TextEdit {
                        Layout.fillWidth: true
                        visible: index % 2 === 0 && text.length > 0
                        text: index % 2 === 0 ? modelData : ''
                        textFormat: TextEdit.MarkdownText
                        readOnly: true; selectByMouse: true; wrapMode: TextEdit.Wrap
                        color: Theme.text; font: Theme.metrics.font
                    }
                    Rectangle {
                        visible: index % 2 === 1
                        Layout.fillWidth: true
                        implicitHeight: codeBody.implicitHeight + Theme.gap * 2
                        color: Theme.background; radius: Theme.radius
                        ColumnLayout {
                            id: codeBody
                            anchors.left: parent.left; anchors.right: parent.right; anchors.top: parent.top; anchors.margins: Theme.gap
                            RowLayout {
                                Layout.fillWidth: true
                                Label { Layout.fillWidth: true; text: modelData.split('\n')[0] || 'code'; color: Theme.muted }
                                IconButton { glyph: 'copy'; text: 'Copy'; onClicked: { code.selectAll(); code.copy(); code.deselect() } }
                            }
                            TextEdit { id: code; Layout.fillWidth: true; text: modelData.substring(modelData.indexOf('\n') + 1); readOnly: true; selectByMouse: true; wrapMode: TextEdit.Wrap; color: Theme.text; font.family: 'monospace' }
                        }
                    }
                }
            }
            Repeater {
                model: bubble.message.tool_events || []
                delegate: Label { required property var modelData; Layout.fillWidth: true; wrapMode: Text.Wrap; color: modelData.ok === false ? Theme.error : Theme.success; text: '↳ ' + (modelData.tool_name || modelData.name || modelData.tool || 'Tool') + ': ' + (modelData.summary || modelData.message || (modelData.ok === false ? 'Failed' : 'Completed')) }
            }
            Repeater { model: bubble.message.warnings || []; delegate: Label { required property var modelData; Layout.fillWidth: true; wrapMode: Text.Wrap; color: Theme.error; text: String(modelData.message || modelData) } }
            RowLayout {
                IconButton { glyph: 'refresh-cw'; enabled: false; visible: !bubble.user }
                IconButton { glyph: 'pencil'; enabled: false; visible: bubble.user }
                IconButton { glyph: 'git-branch'; enabled: false }
                IconButton { glyph: 'trash-2'; enabled: false }
            }
        }
    }
}
