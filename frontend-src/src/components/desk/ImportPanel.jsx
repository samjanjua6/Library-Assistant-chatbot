import { useRef, useState } from 'react'
import { download, request } from '../../lib/api'
import { said, t } from '../../lib/language'
import { Button, DataTable, Notice, Panel, inputClass } from '../ui'

const large = (number) => number.toLocaleString('en-US')

/** Bring in many books from a file: first look at what it would add, then add it. */
export default function ImportPanel({ desk, report, onDone, onClose }) {
  const picker = useRef(null)
  const [file, setFile] = useState(null)
  const [preview, setPreview] = useState(null)
  const [busy, setBusy] = useState(false)

  const send = async (chosenFile, columns, save) => {
    setBusy(true)
    const body = new FormData()
    body.append('file', chosenFile)
    body.append('save', save)
    if (columns) body.append('columns', JSON.stringify(columns))
    try {
      return await (await request(`${desk}/import`, { method: 'POST', body })).json()
    } catch (error) {
      report({ error: error.message })
    } finally {
      setBusy(false)
    }
  }

  const look = async (chosenFile, columns) => {
    const result = await send(chosenFile, columns, false)
    if (!result) return
    report(null)
    setFile(chosenFile)
    setPreview(result)
  }

  const choose = (event) => {
    const [chosenFile] = event.target.files
    event.target.value = '' // so that the same file can be chosen again after a correction
    if (chosenFile) look(chosenFile)
  }

  const fields = preview?.columns.map((column) => column.field)
  const add = async () => {
    const result = await send(file, fields.length ? fields : null, true)
    if (!result) return
    const [first, last] = result.new_numbers ?? []
    onDone({
      message: t('Added to the catalogue. New titles: {titles}, new copies: {copies}.', { titles: large(result.new_titles), copies: large(result.new_copies) }),
      notes: first && [t('Copies without an accession number got {numbers}. Print their labels under Printing.', { numbers: first === last ? String(first) : `${first}-${last}` })],
    })
  }

  const save = (path, name) => download(`${desk}/${path}`, name).catch((error) => report({ error: error.message }))
  const unused = preview?.columns.filter((column) => !column.field && column.heading && column.example).map((column) => column.heading) ?? []
  const nothingNew = preview && !preview.needs_title && preview.new_copies === 0 && preview.new_titles === 0

  return (
    <div className="space-y-6">
      <Button small onClick={onClose}>Back to the books</Button>
      <Panel title="Import books" about="Bring in an accession register from Excel, or standard records (MARC 21) from Koha or another library.">
        <input ref={picker} type="file" className="hidden" accept=".xlsx,.xls,.csv,.tsv,.txt,.mrc,.marc,.xml,.marcxml" onChange={choose} aria-label={t('Choose a file')} />
        <div className="flex flex-wrap items-center gap-2">
          <Button look={preview ? 'plain' : 'main'} disabled={busy} onClick={() => picker.current.click()}>
            {busy ? 'One moment…' : preview ? 'Choose another file' : 'Choose a file'}
          </Button>
          <Button onClick={() => save('import/template', 'books.xlsx')}>Download an Excel template</Button>
          {file && <span className="text-sm text-muted"><bdi>{file.name}</bdi></span>}
        </div>
        <p className="mt-3 text-sm text-muted">
          {t('Files can be .xlsx, .csv, .mrc or .xml, in English or Urdu. Nothing is added until you have seen what is in the file.')}
        </p>
      </Panel>

      {preview && (
        <Panel
          title="What this file adds"
          actions={<Button look="main" disabled={busy || preview.needs_title || nothingNew} onClick={add}>Add to the catalogue</Button>}
        >
          {preview.needs_title
            ? <Notice>Choose which column holds the title.</Notice>
            : nothingNew ? <Notice>There is nothing new in this file.</Notice> : null}
          <dl className="mt-4 first:mt-0 grid grid-cols-2 sm:grid-cols-4 gap-4">
            {[['New titles', preview.new_titles], ['New copies', preview.new_copies], ['Copies already here', preview.already_here], ['Lines left out', preview.left_out]].map(([label, number]) => (
              <div key={label}><dt className="text-sm text-muted">{t(label)}</dt><dd className="text-2xl font-bold">{large(number)}</dd></div>
            ))}
          </dl>
          {unused.length > 0 && (
            <p className="mt-4 text-sm text-warn">{t('Not used from this file: {columns}. If one of these is needed, say what it holds under Columns below.', { columns: unused.join(', ') })}</p>
          )}
          {preview.examples.length > 0 && (
            <div className="mt-6">
              <h3 className="text-sm font-semibold mb-2">{t('The first books')}</h3>
              <DataTable
                columns={['Title', 'Author', 'Call number', 'Year', 'Language', 'Copies']}
                rows={preview.examples.map((book) => [
                  <><bdi className="font-medium">{book.title}</bdi>{book.alt_title && <div className="text-xs text-muted"><bdi>{book.alt_title}</bdi></div>}</>,
                  <bdi>{book.author}</bdi>, book.call_number, book.year, t(book.language ?? ''), book.copies,
                ])}
              />
            </div>
          )}
        </Panel>
      )}

      {preview?.problem_count > 0 && (
        <Panel title={t('Remarks: {count}', { count: large(preview.problem_count) })} about="Correct these in the file and choose it again, or add the books as they are.">
          <div className="max-h-80 overflow-y-auto">
            <DataTable pageSize={20} columns={['Line', '']} rows={preview.problems.map((problem) => [problem.line, said(problem.text)])} />
          </div>
          {preview.problem_count > preview.problems.length && <p className="mt-3 text-xs text-muted">{t('The first {count} are shown.', { count: preview.problems.length })}</p>}
        </Panel>
      )}

      {preview?.columns.length > 0 && (
        <Panel title="Columns" about="Check what each column holds. Change it where it is wrong.">
          <DataTable
            columns={['Column in the file', 'First line', 'Holds']}
            rows={preview.columns.map((column, i) => [
              <bdi className="font-medium">{column.heading || t('Column {number}', { number: i + 1 })}</bdi>,
              <bdi className="text-muted">{column.example}</bdi>,
              <select
                aria-label={t('What {name} holds', { name: column.heading || String(i + 1) })} className={`${inputClass} !py-1.5 min-w-44`} value={column.field ?? ''} disabled={busy}
                onChange={(e) => look(file, fields.map((field, j) => (j === i ? e.target.value || null : field === e.target.value ? null : field)))}
              >
                <option value="">{t('Not used')}</option>
                {preview.choices.map(({ field, label }) => <option key={field} value={field}>{t(label)}</option>)}
              </select>,
            ])}
          />
        </Panel>
      )}

      <Panel title="Export the catalogue" about="Standard records (MARC 21) of all books and copies, for Koha, PakCat or a backup.">
        <div className="flex flex-wrap gap-2">
          <Button onClick={() => save('export?format=mrc', 'catalogue.mrc')}>Download .mrc</Button>
          <Button onClick={() => save('export?format=xml', 'catalogue.xml')}>Download MARCXML</Button>
        </div>
      </Panel>
    </div>
  )
}
