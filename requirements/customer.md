# Customer Creation Requirement

**REQ-01**: As a sales officer, I can add a new customer using the Customer screen so that customer details are stored in the test ERP database.

## Rules
- **Name** is required and cannot be left empty.
- **Phone** must contain digits only (letters should show a validation message).
- Clicking **Save** with valid details saves the customer and shows it in the customer list.
- Clicking **Cancel** discards unsaved input and saves nothing.
- Saved customers must still appear in the customer list after restarting the app.
- The customer list supports paging to the next page when more records exist.

*Note: Duplicate phone number handling is intentionally omitted to demonstrate clarification in QA chat.*
