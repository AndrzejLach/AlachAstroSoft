import SwiftUI

@MainActor @Observable
final class ProcessStore {
    let service: DerotService
    init(service: DerotService) { self.service = service }
}

struct ProcessView: View {
    var body: some View {
        ContentUnavailableView("Process", systemImage: "hammer", description: Text("Being ported."))
            .toolbar { ToolbarItem(placement: .principal) { TabPicker() } }
    }
}
