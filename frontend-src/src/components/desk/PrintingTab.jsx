import { download } from '../../lib/api'
import { Panel, ScanBox } from '../ui'

export default function PrintingTab({ desk, report }) {
  const print = (kind, filename) => async (numbers) => {
    try {
      await download(`${desk}/${kind}?numbers=${encodeURIComponent(numbers)}`, filename)
      report({ message: 'The PDF is in your downloads. Print it at actual size (100%).' })
    } catch (e) {
      report({ error: e.message })
      throw e
    }
  }
  return (
    <div className="grid lg:grid-cols-2 gap-6 items-start">
      <Panel title="Book labels" about="Barcode stickers: 24 on an A4 page, 70 × 37 mm each.">
        <ScanBox numeric={false} label="Accession numbers" hint="For example 1-24, 30" placeholder="1-24" buttonLabel="Download PDF" onScan={print('labels', 'book_labels.pdf')} />
      </Panel>
      <Panel title="Member cards" about="Ten cards on an A4 page, with the photo and a barcode.">
        <ScanBox numeric={false} label="Member numbers" hint="For example 1-10, 15" placeholder="1-10" buttonLabel="Download PDF" onScan={print('cards', 'member_cards.pdf')} />
      </Panel>
    </div>
  )
}
