# Engine mappings

The folder has two mapping files:

- `ME72-mappings.csv` has the ME7.2 rows for the desktop app.
- `porsche-durametric-master-mappings.xlsx` is the full offline index of
  recovered Porsche vehicle and ECU definitions. It has six sheets.

The master workbook covers more modules and vehicles than the desktop app.
Its rows do not make those modules available in the app. The workbook indexes
software definitions. They have not all been checked against real cars.

## ME7.2 CSV

`ME72-mappings.csv` has 261 rows from the ME7.2 definition: 89 measured
values, 11 information fields, 11 input signals, and 150 fault descriptions.
One row describes one field or fault. Empty cells mean that the source
definition did not give a value for that column. They do not mean zero.

The CSV records definition data. The application uses the smaller
`src/diagnostic_studio/resources/me72.json` file at run time. A CSV row does
not prove that a value works on every ME7.2 DME.

| Column | Meaning |
| --- | --- |
| `Module` | Module ID in the source definition. All rows here are `ME72`. |
| `Definition` | Name of the source XML definition. |
| `Kind` | Type of row: `ActualValue`, `Information`, `InputSignal`, or `FaultCode`. |
| `Label` | English name or fault text in the source definition. |
| `ReadCommand` | Read request for an information field, as comma-separated hex bytes. For example, `21,10,03`. |
| `ReqBlock` | Read request for a measured value or input signal, as comma-separated hex bytes. For example, `21,06`. |
| `BlockId` | Source block number that groups values. It is not a byte offset. |
| `FaultId` | Source fault ID. It is a separate value from the Porsche code in `Label`. |
| `Size` | Number of response bytes for a measured value. |
| `Units` | Unit text from the source definition. |
| `DataA` | Formula parameter A from the source definition. |
| `DataB` | Formula parameter B from the source definition. |
| `DataC` | Formula parameter C from the source definition. |
| `DataD` | Formula parameter D from the source definition. |
| `FormulaType` | Source formula selector. The current app uses this with other definition data when it makes its JSON file. |
| `BytePos` | Byte position in the response data, as written in the source. |
| `BitPos` | Bit position or mask for an input signal, as written in the source. |

For the 89 measurements in the app, the JSON file gives the checked byte
offset, size, signed setting, and formula parameters. The decoder reads a
little-endian number and uses `(raw - C) / A * D - B` for unsigned values.
For signed values it uses `raw / A * D - B`. It then converts Celsius to
Fahrenheit for display. Check `me72.py` for the exact decoder behavior.

The CSV came from recovered Durametric XML definitions. Check the right
to share this data and its text before public upload.

## Master workbook

Each sheet has its column names in row 5. Use the filters in that row.
`Start Here` gives a short workbook guide.

### Mappings sheet

| Column | Meaning |
| --- | --- |
| `Vehicles` | Porsche series that link to the ECU definition. `Unlinked` means no vehicle file linked to it. |
| `Module` | Module ID from the ECU definition. |
| `ECU definition` | Source XML file for the ECU. |
| `Protocol` | Protocol name from the ECU definition. |
| `Kind` | Type of entry, such as a measured value, fault, command, or adaptation. |
| `Label` | English text for the entry, when present. |
| `ReadCommand` | Read request bytes from the definition. |
| `ReqBlock` | Request block bytes from the definition. |
| `BlockId` | Source block ID. |
| `Fault ID` | Source fault ID. |
| `PCode` | P-code field from the source, when present. |
| `DisplayCode` | Display code from the source, when present. |
| `BytePos` | Byte position in response data. |
| `BitPos` | Bit position or mask in response data. |
| `StartPos` | Start position from the source definition. |
| `Length` | Length from the source definition. |
| `Size` | Data size from the source definition. |
| `Units` | Unit text from the source definition. |
| `FormulaType` | Formula selector from the source definition. |
| `DataA` to `DataD` | Four formula parameters from the source definition. |
| `SeedKeyRequired` | Security flag from the entry or its section. A blank cell means the source gave no flag. |
| `Other attributes` | Other XML attributes in JSON form. |
| `XML location` | Section and entry position in the source XML. |

### Vehicle Modules sheet

| Column | Meaning |
| --- | --- |
| `Series` | Porsche series in the vehicle definition. |
| `Years` | Model years in the vehicle definition. |
| `Model` | Model name in the vehicle definition. |
| `Module group` | Group for an optional module, when given. |
| `Variant` | Variant text for the module link, when given. |
| `ECU definition` | ECU XML file that the vehicle links to. |
| `Vehicle definition` | Source vehicle XML file. |
| `Optional` | Whether the source marks the module link as optional. |

### ECU Modules sheet

| Column | Meaning |
| --- | --- |
| `Vehicles` | Linked Porsche series, or `Unlinked`. |
| `Module` | Module ID in the ECU definition. |
| `ECU definition` | Source ECU XML file. |
| `Protocol` | Protocol name in that file. |
| `Description` | Short description in that file. |
| `Vehicle links` | Number of vehicle links to that ECU file. |
| `Protocol attributes` | XML protocol attributes in JSON form. |

### Module Functions sheet

| Column | Meaning |
| --- | --- |
| `Vehicles` | Linked Porsche series, or `Unlinked`. |
| `Module` | Module ID in the ECU definition. |
| `ECU definition` | Source ECU XML file. |
| `Protocol` | Protocol name in that file. |
| `Function` | Source function type. |
| `Command bytes` | Command text or bytes in the source function. |
| `Attributes` | XML function attributes in JSON form. |

### Vehicles sheet

| Column | Meaning |
| --- | --- |
| `Series` | Porsche series. |
| `Years` | Model years. |
| `Model` | Model name. |
| `Group` | Vehicle group from the source. |
| `Description` | Vehicle description from the source. |
| `Definition` | Source vehicle XML file. |

The workbook came from recovered Durametric definitions. Check the right
to share this data and its text before public upload.
