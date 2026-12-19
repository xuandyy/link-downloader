import SwiftUI

final class LinkEditor: NSTextView {
    var submit: () -> Void = {}
    var edited: (String) -> Void = { _ in }

    override func keyDown(with event: NSEvent) {
        // 组字时回车交给输入法。主键盘和数字键盘均可提交。
        guard [36, 76].contains(event.keyCode), !hasMarkedText() else {
            super.keyDown(with: event)
            return
        }
        if event.modifierFlags.contains(.shift) {
            insertNewline(nil)
        } else if !event.isARepeat {
            submit()
        }
    }

    override func didChangeText() {
        super.didChangeText()
        edited(string)
    }
}

struct LinkInput: NSViewRepresentable {
    @Binding var text: String
    let navigation: Navigation
    let submit: () -> Void

    func makeNSView(context: Context) -> NSScrollView {
        let scroll = NSTextView.scrollableTextView()
        scroll.drawsBackground = false
        let editor = LinkEditor(frame: scroll.contentView.bounds)
        editor.autoresizingMask = [.width]
        editor.isVerticallyResizable = true
        editor.textContainer?.widthTracksTextView = true
        editor.textContainer?.lineFragmentPadding = 0
        editor.font = .systemFont(ofSize: 15)
        editor.textColor = .labelColor
        editor.drawsBackground = false
        editor.isRichText = false
        editor.allowsUndo = true
        editor.isAutomaticQuoteSubstitutionEnabled = false
        editor.isAutomaticDashSubstitutionEnabled = false
        editor.isAutomaticTextReplacementEnabled = false
        editor.isAutomaticLinkDetectionEnabled = false
        editor.isContinuousSpellCheckingEnabled = false
        editor.setAccessibilityLabel("链接或分享文案")
        scroll.documentView = editor
        navigation.editor = editor
        DispatchQueue.main.async { editor.window?.makeFirstResponder(editor) }
        return scroll
    }

    func updateNSView(_ scroll: NSScrollView, context: Context) {
        guard let editor = scroll.documentView as? LinkEditor else { return }
        editor.edited = { text = $0 }
        editor.submit = submit
        if editor.string != text && !editor.hasMarkedText() { editor.string = text }
    }
}
