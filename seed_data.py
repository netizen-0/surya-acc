from database import db

# Define Structure
structure = {
    "🇮🇳 India": [
        "India 2025", "India 2024", "India 2023", "India 2022", "India 2021", 
        "India 2020", "India 2019", "India 2018", "India 2017", "India 2016", "India 2015", "India 2014"
    ],
    "🇺🇸 USA": [
        "USA 2025", "USA 2024", "USA 2023", "USA 2022", "USA 2021", 
        "USA 2020", "USA 2019", "USA 2018", "USA 2017", "USA 2016", "USA 2015", "USA 2014"
    ]
}

def seed():
    print("Seeding database...")
    
    for cat_name, products in structure.items():
        # Add Category
        # We need to handle duplicates in add_category
        db.add_category(cat_name)
        
        # Get cat_id
        conn = db.get_connection()
        cursor = conn.cursor()
        cursor.execute("SELECT id FROM categories WHERE name = ?", (cat_name,))
        res = cursor.fetchone()
        conn.close()
        
        if not res:
            print(f"Failed to get category {cat_name}")
            continue
            
        cat_id = res[0]
        
        for prod_name in products:
            # Check if product exists to avoid dupes (simple check)
            conn = db.get_connection()
            cursor = conn.cursor()
            cursor.execute("SELECT id FROM products WHERE name = ? AND category_id = ?", (prod_name, cat_id))
            exists = cursor.fetchone()
            conn.close()
            
            if not exists:
                # Default price 100 for now, admin can change later
                db.add_product(cat_id, prod_name, f"High Quality {prod_name} Account", 100.0)
                print(f"Added {prod_name}")
            else:
                print(f"Skipped {prod_name} (Exists)")

    print("Seeding complete! NOTE: Stock is empty so they won't show up in shop until you add stock.")

if __name__ == "__main__":
    seed()
