import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import '..'
import '../components'
ColumnLayout {
    id: page
    required property var host
    RowLayout {
        ComboBox { id: personas; Layout.fillWidth: true; model: page.host.personas; textRole: 'name'; valueRole: 'id' }
        IconButton { text: 'New'; glyph: 'plus'; primary: true; enabled: personas.currentIndex >= 0 && !page.host.busy; onClicked: page.host.api.createChat(personas.currentValue) }
    }
    ListView {
        Layout.fillWidth: true; Layout.fillHeight: true; clip: true; spacing: Theme.gap
        model: page.host.chats
        delegate: RowLayout {
            required property var modelData
            width: ListView.view.width
            IconButton { Layout.fillWidth: true; text: (modelData.title || 'Conversation') + ' · ' + page.host.personaName(modelData.persona_id); selected: modelData.id === page.host.chatId; onClicked: page.host.openChat(modelData) }
            IconButton { glyph: 'trash-2'; enabled: !page.host.busy; onClicked: { confirm.targetId = modelData.id; confirm.open() } }
        }
        ScrollBar.vertical: ScrollBar {}
    }
    Dialog { id: confirm; property string targetId; title: 'Delete conversation?'; standardButtons: Dialog.Ok | Dialog.Cancel; anchors.centerIn: Overlay.overlay; onAccepted: page.host.api.deleteChat(targetId) }
}
