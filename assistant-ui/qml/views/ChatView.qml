import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import '..'
import '../components'
ColumnLayout {
    id: view
    required property var host
    spacing: Theme.gap
    ListView {
        id: history
        Layout.fillWidth: true; Layout.fillHeight: true
        clip: true; spacing: Theme.gap
        model: view.host.messages
        delegate: MessageBubble { required property var modelData; width: ListView.view.width; message: modelData }
        onCountChanged: Qt.callLater(positionViewAtEnd)
        ScrollBar.vertical: ScrollBar {}
        Label { anchors.centerIn: parent; visible: history.count === 0; text: 'Start a conversation'; color: Theme.muted }
    }
    BusyIndicator { Layout.alignment: Qt.AlignHCenter; running: view.host.busy; visible: running }
    Rectangle {
        Layout.fillWidth: true
        implicitHeight: composer.implicitHeight + Theme.gap * 2
        radius: Theme.radius; color: Theme.surface
        ColumnLayout {
            id: composer
            anchors.left: parent.left; anchors.right: parent.right; anchors.top: parent.top; anchors.margins: Theme.gap
            ScrollView {
                Layout.fillWidth: true
                Layout.preferredHeight: Math.min(input.implicitHeight, view.height * 0.25)
                TextArea { id: input; placeholderText: 'Message your companion…'; color: Theme.text; placeholderTextColor: Theme.muted; wrapMode: TextEdit.Wrap; enabled: !view.host.busy && !!view.host.chatId; background: null
                    Keys.onReturnPressed: event => { if (!(event.modifiers & Qt.ShiftModifier)) { view.send(); event.accepted = true } }
                }
            }
            RowLayout {
                Label { Layout.fillWidth: true; text: 'Local session · Shift+Enter for newline'; color: Theme.muted; wrapMode: Text.Wrap }
                IconButton { glyph: 'arrow-up'; primary: true; enabled: input.enabled && input.text.trim().length > 0; onClicked: view.send() }
            }
        }
    }
    function send() { if (!input.enabled || !input.text.trim()) return; host.send(input.text.trim()); input.clear() }
}
