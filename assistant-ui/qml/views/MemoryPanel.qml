import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import '..'
import '../components'
ColumnLayout {
    id: page
    required property var host
    RowLayout {
        ComboBox { id: filter; Layout.fillWidth: true; model: [{id:'',name:'All personas'}].concat(page.host.personas); textRole: 'name'; valueRole: 'id'; onActivated: page.host.api.listMemories(currentValue) }
        IconButton { glyph: 'refresh-cw'; onClicked: page.host.api.listMemories(filter.currentValue || '') }
    }
    ListView {
        Layout.fillWidth: true; Layout.fillHeight: true; clip: true; spacing: Theme.gap; model: page.host.memories
        delegate: Rectangle {
            required property var modelData
            width: ListView.view.width; height: implicitHeight; implicitHeight: line.implicitHeight + Theme.gap * 2; color: Theme.surface; radius: Theme.radius
            RowLayout { id: line; anchors.left: parent.left; anchors.right: parent.right; anchors.top: parent.top; anchors.margins: Theme.gap
                Label { Layout.fillWidth: true; text: modelData.text || modelData.content || ''; color: Theme.text; wrapMode: Text.Wrap }
                IconButton { glyph: 'trash-2'; onClicked: { confirm.targetId = modelData.id; confirm.open() } }
            }
        }
        ScrollBar.vertical: ScrollBar {}
    }
    Dialog { id: confirm; property string targetId; title: 'Delete memory?'; standardButtons: Dialog.Ok | Dialog.Cancel; anchors.centerIn: Overlay.overlay; onAccepted: page.host.api.deleteMemory(targetId) }
}
