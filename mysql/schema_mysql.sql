-- Z-Nxt Payslip - MySQL schema (auto-generated)
-- utf8mb4 recommended (emoji/regional text safe).
SET FOREIGN_KEY_CHECKS = 0;

DROP TABLE IF EXISTS `employee`;
CREATE TABLE employee (
	id INTEGER NOT NULL AUTO_INCREMENT, 
	emp_code VARCHAR(30) NOT NULL, 
	name VARCHAR(120) NOT NULL, 
	email VARCHAR(120) NOT NULL, 
	password_hash VARCHAR(255) NOT NULL, 
	`role` VARCHAR(20), 
	photo VARCHAR(255), 
	department VARCHAR(80), 
	designation VARCHAR(80), 
	joining_date DATE, 
	father_name VARCHAR(120), 
	mother_name VARCHAR(120), 
	dob DATE, 
	gender VARCHAR(20), 
	marital_status VARCHAR(20), 
	blood_group VARCHAR(10), 
	personal_phone VARCHAR(20), 
	personal_email VARCHAR(120), 
	address VARCHAR(255), 
	permanent_address VARCHAR(255), 
	emergency_name VARCHAR(120), 
	emergency_phone VARCHAR(20), 
	pan VARCHAR(20), 
	aadhaar VARCHAR(20), 
	uan VARCHAR(30), 
	pf_number VARCHAR(40), 
	esi_number VARCHAR(40), 
	employment_type VARCHAR(30), 
	work_location VARCHAR(120), 
	reporting_manager VARCHAR(120), 
	basic FLOAT, 
	hra FLOAT, 
	allowances FLOAT, 
	bank_name VARCHAR(120), 
	bank_account VARCHAR(40), 
	ifsc VARCHAR(20), 
	cl_balance FLOAT, 
	el_balance FLOAT, 
	last_leave_cycle INTEGER, 
	opening_cl FLOAT, 
	opening_el FLOAT, 
	leave_start_date DATE, 
	resignation_date DATE, 
	active BOOL, 
	must_change_password BOOL, 
	PRIMARY KEY (id), 
	UNIQUE (emp_code), 
	UNIQUE (email)
);

DROP TABLE IF EXISTS `project`;
CREATE TABLE project (
	id INTEGER NOT NULL AUTO_INCREMENT, 
	name VARCHAR(150) NOT NULL, 
	client VARCHAR(150), 
	description TEXT, 
	status VARCHAR(20), 
	start_date DATE, 
	end_date DATE, 
	created_at DATETIME, 
	PRIMARY KEY (id)
);

DROP TABLE IF EXISTS `holiday`;
CREATE TABLE holiday (
	id INTEGER NOT NULL AUTO_INCREMENT, 
	date DATE NOT NULL, 
	name VARCHAR(120) NOT NULL, 
	PRIMARY KEY (id), 
	UNIQUE (date)
);

DROP TABLE IF EXISTS `setting`;
CREATE TABLE setting (
	`key` VARCHAR(60) NOT NULL, 
	value TEXT, 
	PRIMARY KEY (`key`)
);

DROP TABLE IF EXISTS `attendance`;
CREATE TABLE attendance (
	id INTEGER NOT NULL AUTO_INCREMENT, 
	employee_id INTEGER NOT NULL, 
	date DATE NOT NULL, 
	status VARCHAR(20) NOT NULL, 
	hours FLOAT, 
	note VARCHAR(255), 
	approved BOOL, 
	filled_at DATETIME, 
	PRIMARY KEY (id), 
	CONSTRAINT uix_emp_date UNIQUE (employee_id, date), 
	FOREIGN KEY(employee_id) REFERENCES employee (id)
);

DROP TABLE IF EXISTS `payslip`;
CREATE TABLE payslip (
	id INTEGER NOT NULL AUTO_INCREMENT, 
	employee_id INTEGER NOT NULL, 
	month INTEGER NOT NULL, 
	year INTEGER NOT NULL, 
	gross FLOAT, 
	per_day FLOAT, 
	present_days FLOAT, 
	paid_leave_days FLOAT, 
	weekoff_days FLOAT, 
	holiday_days FLOAT, 
	absent_days FLOAT, 
	half_days FLOAT, 
	deduction FLOAT, 
	net FLOAT, 
	status VARCHAR(20), 
	generated_at DATETIME, 
	paid_at DATETIME, 
	emailed_at DATETIME, 
	payment_ref VARCHAR(60), 
	payment_mode VARCHAR(20), 
	payment_proof VARCHAR(255), 
	details_json TEXT, 
	PRIMARY KEY (id), 
	CONSTRAINT uix_emp_month UNIQUE (employee_id, month, year), 
	FOREIGN KEY(employee_id) REFERENCES employee (id)
);

DROP TABLE IF EXISTS `payroll_adjustment`;
CREATE TABLE payroll_adjustment (
	id INTEGER NOT NULL AUTO_INCREMENT, 
	employee_id INTEGER NOT NULL, 
	year INTEGER NOT NULL, 
	month INTEGER NOT NULL, 
	label VARCHAR(60) NOT NULL, 
	amount FLOAT, 
	taxable BOOL, 
	note VARCHAR(255), 
	created_at DATETIME, 
	PRIMARY KEY (id), 
	FOREIGN KEY(employee_id) REFERENCES employee (id)
);

DROP TABLE IF EXISTS `education`;
CREATE TABLE education (
	id INTEGER NOT NULL AUTO_INCREMENT, 
	employee_id INTEGER NOT NULL, 
	degree VARCHAR(120), 
	specialization VARCHAR(120), 
	institution VARCHAR(200), 
	board_university VARCHAR(150), 
	start_year VARCHAR(10), 
	year_of_passing VARCHAR(10), 
	grade VARCHAR(40), 
	roll_number VARCHAR(60), 
	education_type VARCHAR(30), 
	location VARCHAR(120), 
	verification_status VARCHAR(20), 
	document VARCHAR(255), 
	PRIMARY KEY (id), 
	FOREIGN KEY(employee_id) REFERENCES employee (id)
);

DROP TABLE IF EXISTS `generated_letter`;
CREATE TABLE generated_letter (
	id INTEGER NOT NULL AUTO_INCREMENT, 
	employee_id INTEGER, 
	recipient_name VARCHAR(160), 
	recipient_email VARCHAR(160), 
	letter_type VARCHAR(40) NOT NULL, 
	title VARCHAR(160), 
	data_json TEXT, 
	filename VARCHAR(255), 
	created_at DATETIME, 
	created_by VARCHAR(120), 
	emailed_at DATETIME, 
	PRIMARY KEY (id), 
	FOREIGN KEY(employee_id) REFERENCES employee (id)
);

DROP TABLE IF EXISTS `employee_project`;
CREATE TABLE employee_project (
	id INTEGER NOT NULL AUTO_INCREMENT, 
	employee_id INTEGER NOT NULL, 
	project_id INTEGER NOT NULL, 
	`role` VARCHAR(80), 
	from_date DATE, 
	to_date DATE, 
	active BOOL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(employee_id) REFERENCES employee (id), 
	FOREIGN KEY(project_id) REFERENCES project (id)
);

DROP TABLE IF EXISTS `audit_log`;
CREATE TABLE audit_log (
	id INTEGER NOT NULL AUTO_INCREMENT, 
	at DATETIME, 
	actor_id INTEGER, 
	actor_name VARCHAR(120), 
	actor_code VARCHAR(30), 
	action VARCHAR(50) NOT NULL, 
	target_type VARCHAR(40), 
	target_id INTEGER, 
	target_label VARCHAR(160), 
	detail VARCHAR(400), 
	ip VARCHAR(50), 
	PRIMARY KEY (id)
);

SET FOREIGN_KEY_CHECKS = 1;